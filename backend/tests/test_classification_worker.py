import asyncio
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from sqlalchemy.exc import SQLAlchemyError

from app.classification_worker import ClassificationWorker, load_local_provider
from app.classification_jobs import ClassificationJob
from app.local_model import LocalTransformersProvider
from app import main


class ClassificationWorkerLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_worker_pauses_without_migration_and_does_not_load_model(self):
        class Result:
            def scalar_one(self):
                return False

        class Session:
            async def execute(self, statement, parameters=None):
                return Result()

            async def rollback(self):
                return None

        class SessionContext:
            async def __aenter__(self):
                return Session()

            async def __aexit__(self, exc_type, exc_value, traceback):
                return False

        worker = ClassificationWorker(
            lambda: SessionContext(),
            model_path=Path("configured-but-not-loaded"),
            timezone_name="UTC",
        )
        with (
            patch("app.classification_worker.load_local_provider") as load_provider,
            self.assertLogs("uvicorn.error", level="WARNING"),
        ):
            self.assertIsNone(await worker.run_once())
        load_provider.assert_not_called()

    async def test_fastapi_lifespan_starts_and_stops_worker(self):
        state = SimpleNamespace()
        application = SimpleNamespace(state=state)

        class FakeWorker:
            def __init__(self, *args, **kwargs):
                self.started = asyncio.Event()
                self.stopped = asyncio.Event()

            async def run(self):
                self.started.set()
                await self.stopped.wait()

            def stop(self):
                self.stopped.set()

        with (
            patch("app.main.ClassificationWorker", FakeWorker),
            patch("app.main.GmailSyncWorker", FakeWorker),
            patch("app.main.engine") as mocked_engine,
        ):
            mocked_engine.dispose = AsyncMock()
            async with main.lifespan(application):
                await asyncio.wait_for(
                    application.state.classification_worker.started.wait(),
                    timeout=1,
                )
                await asyncio.wait_for(
                    application.state.gmail_sync_worker.started.wait(),
                    timeout=1,
                )
            mocked_engine.dispose.assert_awaited_once()

        self.assertTrue(application.state.classification_worker.stopped.is_set())
        self.assertTrue(application.state.gmail_sync_worker.stopped.is_set())

    def test_missing_local_model_uses_rules_fallback_without_logging_path(self):
        missing_path = Path("sensitive-local-model-path")
        with self.assertLogs("uvicorn.error", level="WARNING") as logs:
            provider = load_local_provider(missing_path)
        self.assertIsNone(provider)
        self.assertNotIn(str(missing_path), "\n".join(logs.output))

    def test_no_model_path_does_not_attempt_provider_loading(self):
        with patch.object(
            LocalTransformersProvider,
            "__init__",
            side_effect=AssertionError("provider must not be loaded"),
        ):
            self.assertIsNone(load_local_provider(None))

    def test_worker_rejects_invalid_timing_configuration(self):
        with self.assertRaises(ValueError):
            ClassificationWorker(
                None,
                model_path=None,
                timezone_name="UTC",
                lease_timeout_seconds=1,
            )

    async def test_heartbeat_database_failure_cancels_inference_for_recovery(self):
        stopped = asyncio.Event()

        class Session:
            async def execute(self, statement, parameters=None):
                raise SQLAlchemyError("synthetic database failure")

        class SessionContext:
            async def __aenter__(self):
                return Session()

            async def __aexit__(self, exc_type, exc_value, traceback):
                return False

        class BlockingWorker(ClassificationWorker):
            async def _process_job(self, job):
                try:
                    await asyncio.Event().wait()
                finally:
                    stopped.set()

        worker = BlockingWorker(
            lambda: SessionContext(),
            model_path=None,
            timezone_name="UTC",
            lease_timeout_seconds=3,
        )
        job = ClassificationJob(
            job_id="00000000-0000-0000-0000-000000000001",
            payload={"message_id": "00000000-0000-0000-0000-000000000002"},
            attempts=1,
            max_attempts=5,
            worker_id="heartbeat-test",
        )
        with self.assertLogs("uvicorn.error", level="ERROR"):
            await worker._process_with_heartbeat(job)
        self.assertTrue(stopped.is_set())


if __name__ == "__main__":
    unittest.main()
