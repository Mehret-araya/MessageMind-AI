import asyncio
import logging
from pathlib import Path
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError

from .classification import ClassificationProvider, ProviderUnavailable
from .classification_jobs import (
    ClassificationJob,
    claim_next_classification_job,
    classification_schema_ready,
    enqueue_unclassified_messages,
    heartbeat_classification_job,
    process_claimed_classification_job,
    recover_interrupted_classification_jobs,
)
from .local_model import LocalTransformersProvider


logger = logging.getLogger("uvicorn.error")


def load_local_provider(model_path: Path | None) -> ClassificationProvider | None:
    if model_path is None:
        return None
    try:
        return LocalTransformersProvider(model_path)
    except ProviderUnavailable:
        logger.warning(
            "Local classification model unavailable; deterministic review fallback enabled."
        )
        return None


class ClassificationWorker:
    def __init__(
        self,
        session_factory,
        *,
        model_path: Path | None,
        timezone_name: str,
        poll_interval_seconds: float = 2,
        lease_timeout_seconds: int = 300,
        retry_base_seconds: int = 30,
        enqueue_batch_size: int = 100,
        worker_id: str | None = None,
        provider: ClassificationProvider | None = None,
    ):
        if poll_interval_seconds <= 0:
            raise ValueError("classification worker poll interval must be positive")
        if lease_timeout_seconds < 3:
            raise ValueError("classification worker lease timeout must be at least 3")
        if retry_base_seconds < 1:
            raise ValueError("classification retry base must be positive")
        if enqueue_batch_size < 1:
            raise ValueError("classification enqueue batch must be positive")
        self.session_factory = session_factory
        self.model_path = model_path
        self.timezone_name = timezone_name
        self.poll_interval_seconds = poll_interval_seconds
        self.lease_timeout_seconds = lease_timeout_seconds
        self.retry_base_seconds = retry_base_seconds
        self.enqueue_batch_size = enqueue_batch_size
        self.worker_id = worker_id or f"classifier-{uuid4()}"
        self.provider = provider
        self._provider_initialized = provider is not None
        self._stop = asyncio.Event()
        self._schema_wait_logged = False

    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        while not self._stop.is_set():
            try:
                job = await self._claim_ready_job()
                if job is not None:
                    await self._ensure_provider()
                    await self._process_with_heartbeat(job)
                    continue
            except asyncio.CancelledError:
                raise
            except SQLAlchemyError as exc:
                logger.error(
                    "Classification worker database operation failed "
                    "exception_type=%s",
                    type(exc).__name__,
                )
            except Exception as exc:
                logger.error(
                    "Classification worker iteration failed exception_type=%s",
                    type(exc).__name__,
                )
            await self._wait_for_next_poll()

    async def run_once(self) -> ClassificationJob | None:
        job = await self._claim_ready_job()
        if job is not None:
            await self._ensure_provider()
            await self._process_with_heartbeat(job)
        return job

    async def _ensure_provider(self) -> None:
        if self._provider_initialized:
            return
        if self.model_path is not None:
            self.provider = await asyncio.to_thread(
                load_local_provider,
                self.model_path,
            )
        self._provider_initialized = True
        if self.provider is None:
            logger.info(
                "Classification worker using deterministic rules and review fallback."
            )

    async def _claim_ready_job(self) -> ClassificationJob | None:
        async with self.session_factory() as session:
            if not await classification_schema_ready(session):
                if not self._schema_wait_logged:
                    logger.warning(
                        "Classification worker paused; required database migration is absent."
                    )
                    self._schema_wait_logged = True
                await session.rollback()
                return None

            self._schema_wait_logged = False
            await recover_interrupted_classification_jobs(
                session,
                lease_timeout_seconds=self.lease_timeout_seconds,
                retry_base_seconds=self.retry_base_seconds,
            )
            await enqueue_unclassified_messages(
                session,
                limit=self.enqueue_batch_size,
            )
            return await claim_next_classification_job(
                session,
                self.worker_id,
            )

    async def _process_with_heartbeat(self, job: ClassificationJob) -> None:
        processing = asyncio.create_task(
            self._process_job(job),
            name=f"classification-job-{job.job_id}",
        )
        heartbeat_interval = max(1, self.lease_timeout_seconds // 3)
        try:
            while not processing.done():
                done, _ = await asyncio.wait(
                    {processing},
                    timeout=heartbeat_interval,
                )
                if done:
                    break
                async with self.session_factory() as session:
                    renewed = await heartbeat_classification_job(session, job)
                if not renewed:
                    processing.cancel()
                    await asyncio.gather(processing, return_exceptions=True)
                    logger.warning(
                        "Classification job lease lost; job_id=%s",
                        job.job_id,
                    )
                    return
            await processing
        except asyncio.CancelledError:
            if not processing.done():
                processing.cancel()
                await asyncio.gather(processing, return_exceptions=True)
            raise
        except SQLAlchemyError as exc:
            if not processing.done():
                processing.cancel()
                await asyncio.gather(processing, return_exceptions=True)
            logger.error(
                "Classification job persistence failed exception_type=%s",
                type(exc).__name__,
            )
        except Exception as exc:
            if not processing.done():
                processing.cancel()
                await asyncio.gather(processing, return_exceptions=True)
            logger.error(
                "Classification job failed exception_type=%s",
                type(exc).__name__,
            )

    async def _process_job(self, job: ClassificationJob) -> None:
        await process_claimed_classification_job(
            self.session_factory,
            job,
            self.provider,
            timezone_name=self.timezone_name,
            retry_base_seconds=self.retry_base_seconds,
        )

    async def _wait_for_next_poll(self) -> None:
        try:
            await asyncio.wait_for(
                self._stop.wait(),
                timeout=self.poll_interval_seconds,
            )
        except TimeoutError:
            return
