import asyncio
import logging
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from .gmail_sync import GmailSyncError, GmailSynchronizer


logger = logging.getLogger("uvicorn.error")
SYNC_JOB_TYPE = "gmail_sync"
SYNC_JOB_MAX_ATTEMPTS = 5
DAILY_RECONCILIATION_SECONDS = 86_400
SYNC_ERROR_CODES = {
    "gmail_history_expired",
    "gmail_account_not_connected",
    "gmail_sync_state_unavailable",
    "oauth_not_configured",
    "oauth_refresh_unavailable",
    "oauth_refresh_rejected",
    "gmail_api_unavailable",
    "gmail_api_rejected",
    "gmail_api_disabled",
    "gmail_insufficient_permissions",
    "gmail_api_rate_limited",
    "gmail_api_server_error",
    "gmail_profile_unavailable",
    "invalid_gmail_profile",
    "invalid_gmail_response",
    "invalid_gmail_pagination",
    "invalid_gmail_message",
    "invalid_sync_job",
    "invalid_account_id",
    "invalid_sync_mode",
    "sync_internal_error",
    "gmail_sync_worker_interrupted",
}


@dataclass(frozen=True)
class GmailSyncJob:
    job_id: str
    account_id: str
    mode: str
    attempts: int
    max_attempts: int
    worker_id: str


def retry_delay_seconds(attempts: int, *, base_seconds: int = 30) -> int:
    if attempts < 1 or base_seconds < 1:
        raise ValueError("sync retry values must be positive")
    return min(3600, base_seconds * (2 ** min(attempts - 1, 10)))


async def enqueue_gmail_sync_job(
    session,
    account_id: str,
    *,
    mode: str = "manual",
) -> str | None:
    try:
        account_uuid = UUID(account_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("account_id must be a UUID") from exc
    if mode not in {"manual", "reconcile"}:
        raise ValueError("unsupported Gmail synchronization mode")

    account = (
        await session.execute(
            text(
                """
                SELECT id
                FROM gmail_accounts
                WHERE id = :account_id
                  AND is_active = TRUE
                FOR UPDATE
                """
            ),
            {"account_id": account_uuid},
        )
    ).mappings().first()
    if account is None:
        return None

    await session.execute(
        text(
            """
            SELECT pg_advisory_xact_lock(
                hashtext('gmail_sync:' || CAST(:account_id AS text))::bigint
            )
            """
        ),
        {"account_id": str(account_uuid)},
    )
    result = await session.execute(
        text(
            """
            INSERT INTO background_jobs (
                job_type, payload, status, max_attempts
            )
            SELECT
                :job_type,
                jsonb_build_object(
                    'account_id', CAST(:account_id AS text),
                    'mode', CAST(:mode AS text)
                ),
                'pending',
                :max_attempts
            WHERE NOT EXISTS (
                SELECT 1
                FROM background_jobs
                WHERE job_type = :job_type
                  AND payload ->> 'account_id' = CAST(:account_id AS text)
                  AND status IN ('pending', 'processing')
            )
            RETURNING id::text AS job_id
            """
        ),
        {
            "job_type": SYNC_JOB_TYPE,
            "account_id": str(account_uuid),
            "mode": mode,
            "max_attempts": SYNC_JOB_MAX_ATTEMPTS,
        },
    )
    row = result.mappings().first()
    return str(row["job_id"]) if row else None


async def enqueue_due_reconciliations(session) -> int:
    result = await session.execute(
        text(
            """
            SELECT state.account_id::text AS account_id
            FROM gmail_sync_state AS state
            JOIN gmail_accounts AS account
              ON account.id = state.account_id
            WHERE account.is_active = TRUE
              AND state.initial_backfill_completed = TRUE
              AND (
                  state.last_reconciliation_at IS NULL
                  OR state.last_reconciliation_at
                      <= NOW() - (:interval_seconds * INTERVAL '1 second')
              )
              AND NOT EXISTS (
                  SELECT 1
                  FROM background_jobs AS job
                  WHERE job.job_type = :job_type
                    AND job.payload ->> 'account_id' = state.account_id::text
                    AND job.status IN ('pending', 'processing')
              )
              AND NOT EXISTS (
                  SELECT 1
                  FROM background_jobs AS previous
                  WHERE previous.job_type = :job_type
                    AND previous.payload ->> 'account_id' = state.account_id::text
                    AND previous.status IN ('failed', 'dead_letter')
                    AND previous.created_at
                        > NOW() - (:interval_seconds * INTERVAL '1 second')
              )
            ORDER BY state.last_reconciliation_at NULLS FIRST
            """
        ),
        {
            "interval_seconds": DAILY_RECONCILIATION_SECONDS,
            "job_type": SYNC_JOB_TYPE,
        },
    )
    account_ids = [row["account_id"] for row in result.mappings().all()]
    created = 0
    for account_id in account_ids:
        created += int(
            await enqueue_gmail_sync_job(
                session,
                account_id,
                mode="reconcile",
            )
            is not None
        )
    await session.commit()
    return created


async def recover_interrupted_gmail_sync_jobs(
    session,
    *,
    lease_timeout_seconds: int,
    retry_base_seconds: int = 30,
) -> int:
    if lease_timeout_seconds < 1 or retry_base_seconds < 1:
        raise ValueError("sync recovery timing values must be positive")
    result = await session.execute(
        text(
            """
            WITH stale_jobs AS (
                SELECT id, attempts, max_attempts
                FROM background_jobs
                WHERE job_type = :job_type
                  AND status = 'processing'
                  AND (
                      locked_at IS NULL
                      OR locked_at <= NOW()
                          - (:lease_timeout_seconds * INTERVAL '1 second')
                  )
                ORDER BY locked_at NULLS FIRST, created_at
                FOR UPDATE SKIP LOCKED
            )
            UPDATE background_jobs AS job
            SET status = CASE
                    WHEN stale_jobs.attempts >= stale_jobs.max_attempts
                        THEN 'dead_letter'
                    ELSE 'pending'
                END,
                available_at = CASE
                    WHEN stale_jobs.attempts >= stale_jobs.max_attempts
                        THEN job.available_at
                    ELSE NOW() + (
                        LEAST(
                            3600,
                            :retry_base_seconds
                                * (2 ^ LEAST(stale_jobs.attempts - 1, 10))
                        ) * INTERVAL '1 second'
                    )
                END,
                locked_at = NULL,
                locked_by = NULL,
                last_error = 'gmail_sync_worker_interrupted',
                updated_at = NOW()
            FROM stale_jobs
            WHERE job.id = stale_jobs.id
            RETURNING job.id
            """
        ),
        {
            "job_type": SYNC_JOB_TYPE,
            "lease_timeout_seconds": lease_timeout_seconds,
            "retry_base_seconds": retry_base_seconds,
        },
    )
    count = len(result.all())
    await session.commit()
    return count


async def claim_next_gmail_sync_job(
    session,
    worker_id: str,
) -> GmailSyncJob | None:
    result = await session.execute(
        text(
            """
            WITH candidate AS (
                SELECT id
                FROM background_jobs AS candidate_job
                WHERE job_type = :job_type
                  AND status = 'pending'
                  AND available_at <= NOW()
                  AND attempts < max_attempts
                  AND EXISTS (
                      SELECT 1
                      FROM gmail_accounts AS account
                      WHERE account.is_active = TRUE
                        AND account.id::text =
                            candidate_job.payload ->> 'account_id'
                  )
                ORDER BY available_at, created_at
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            UPDATE background_jobs AS job
            SET status = 'processing',
                attempts = attempts + 1,
                locked_at = NOW(),
                locked_by = :worker_id,
                updated_at = NOW()
            FROM candidate
            WHERE job.id = candidate.id
            RETURNING job.id::text AS job_id,
                      job.payload,
                      job.attempts,
                      job.max_attempts
            """
        ),
        {"job_type": SYNC_JOB_TYPE, "worker_id": worker_id},
    )
    row = result.mappings().first()
    await session.commit()
    if row is None:
        return None
    payload = row["payload"]
    if not isinstance(payload, dict):
        raise GmailSyncError("invalid_sync_job", retryable=False)
    account_id = payload.get("account_id")
    mode = payload.get("mode")
    try:
        UUID(account_id)
    except (TypeError, ValueError) as exc:
        raise GmailSyncError("invalid_sync_job", retryable=False) from exc
    if mode not in {"manual", "reconcile"}:
        raise GmailSyncError("invalid_sync_job", retryable=False)
    return GmailSyncJob(
        job_id=row["job_id"],
        account_id=account_id,
        mode=mode,
        attempts=row["attempts"],
        max_attempts=row["max_attempts"],
        worker_id=worker_id,
    )


async def heartbeat_gmail_sync_job(session, job: GmailSyncJob) -> bool:
    result = await session.execute(
        text(
            """
            UPDATE background_jobs
            SET locked_at = NOW(),
                updated_at = NOW()
            WHERE id = :job_id
              AND status = 'processing'
              AND locked_by = :worker_id
            RETURNING id
            """
        ),
        {"job_id": UUID(job.job_id), "worker_id": job.worker_id},
    )
    renewed = result.first() is not None
    await session.commit()
    return renewed


async def complete_gmail_sync_job(session, job: GmailSyncJob) -> None:
    await session.execute(
        text(
            """
            UPDATE background_jobs
            SET status = 'completed',
                locked_at = NULL,
                locked_by = NULL,
                completed_at = NOW(),
                last_error = NULL,
                updated_at = NOW()
            WHERE id = :job_id
              AND status = 'processing'
              AND locked_by = :worker_id
            """
        ),
        {"job_id": UUID(job.job_id), "worker_id": job.worker_id},
    )
    await session.commit()


async def fail_gmail_sync_job(
    session,
    job: GmailSyncJob,
    error: GmailSyncError,
    *,
    retry_base_seconds: int = 30,
) -> None:
    account = (
        await session.execute(
            text(
                """
                SELECT id
                FROM gmail_accounts
                WHERE id = :account_id
                  AND is_active = TRUE
                FOR UPDATE
                """
            ),
            {"account_id": UUID(job.account_id)},
        )
    ).mappings().first()
    if account is None:
        await session.rollback()
        return

    retryable = error.retryable
    exhausted = job.attempts >= job.max_attempts
    if not retryable:
        next_status = "failed"
    elif exhausted:
        next_status = "dead_letter"
    else:
        next_status = "pending"
    delay = (
        retry_delay_seconds(job.attempts, base_seconds=retry_base_seconds)
        if retryable and not exhausted
        else 0
    )

    await session.execute(
        text(
            """
            UPDATE background_jobs
            SET status = :status,
                available_at = CASE
                    WHEN :delay_seconds > 0
                        THEN NOW() + (:delay_seconds * INTERVAL '1 second')
                    ELSE available_at
                END,
                locked_at = NULL,
                locked_by = NULL,
                last_error = :error_code,
                updated_at = NOW()
            WHERE id = :job_id
              AND status = 'processing'
              AND locked_by = :worker_id
            """
        ),
        {
            "job_id": UUID(job.job_id),
            "worker_id": job.worker_id,
            "status": next_status,
            "delay_seconds": delay,
            "error_code": error.code,
        },
    )
    await session.execute(
        text(
            """
            UPDATE gmail_sync_state
            SET last_error = :error_code,
                updated_at = NOW()
            WHERE account_id = :account_id
            """
        ),
        {"account_id": UUID(job.account_id), "error_code": error.code},
    )
    await session.execute(
        text(
            """
            INSERT INTO processing_errors (
                job_id, error_type, error_message, retryable
            )
            VALUES (
                :job_id, 'gmail_sync', :error_code, :retryable
            )
            """
        ),
        {
            "job_id": UUID(job.job_id),
            "error_code": error.code,
            "retryable": retryable,
        },
    )
    await session.commit()


async def gmail_sync_status(session, account_id: UUID) -> dict[str, Any]:
    result = await session.execute(
        text(
            """
            SELECT
                account.id::text AS account_id,
                account.is_active,
                (account.encrypted_refresh_token <> '') AS credentials_stored,
                state.initial_backfill_completed,
                state.last_successful_sync_at,
                state.last_reconciliation_at,
                state.last_error,
                job.status AS job_status,
                job.last_error AS job_error
            FROM gmail_accounts AS account
            LEFT JOIN gmail_sync_state AS state
              ON state.account_id = account.id
            LEFT JOIN LATERAL (
                SELECT status, last_error
                FROM background_jobs
                WHERE job_type = :job_type
                  AND payload ->> 'account_id' = account.id::text
                ORDER BY created_at DESC, id DESC
                LIMIT 1
            ) AS job ON TRUE
            WHERE account.id = :account_id
            ORDER BY account.connected_at DESC
            LIMIT 2
            """
        ),
        {"job_type": SYNC_JOB_TYPE, "account_id": account_id},
    )
    rows = result.mappings().all()
    if not rows:
        return {
            "status": "not_connected",
            "credentials_stored": False,
            "initial_backfill_completed": False,
            "last_successful_sync_at": None,
            "last_reconciliation_at": None,
            "last_error": None,
        }
    if len(rows) > 1:
        raise GmailSyncError("multiple_active_accounts_not_supported", retryable=False)
    row = rows[0]
    is_active = row.get("is_active", True)
    credentials_stored = bool(row.get("credentials_stored", False))
    if not is_active:
        return {
            "status": "not_connected",
            "credentials_stored": credentials_stored,
            "initial_backfill_completed": False,
            "last_successful_sync_at": None,
            "last_reconciliation_at": None,
            "last_error": None,
        }
    error_code = row["last_error"] or row["job_error"]
    if error_code is not None and error_code not in SYNC_ERROR_CODES:
        error_code = "sync_failed"
    return {
        "status": row["job_status"] or "idle",
        "credentials_stored": credentials_stored,
        "initial_backfill_completed": bool(row["initial_backfill_completed"]),
        "last_successful_sync_at": row["last_successful_sync_at"],
        "last_reconciliation_at": row["last_reconciliation_at"],
        "last_error": error_code,
    }


class GmailSyncWorker:
    def __init__(
        self,
        session_factory,
        *,
        poll_interval_seconds: float = 5,
        lease_timeout_seconds: int = 900,
        retry_base_seconds: int = 30,
        worker_id: str | None = None,
        synchronizer: GmailSynchronizer | None = None,
    ):
        if poll_interval_seconds <= 0:
            raise ValueError("Gmail sync poll interval must be positive")
        if lease_timeout_seconds < 3:
            raise ValueError("Gmail sync lease timeout must be at least 3")
        if retry_base_seconds < 1:
            raise ValueError("Gmail sync retry base must be positive")
        self.session_factory = session_factory
        self.poll_interval_seconds = poll_interval_seconds
        self.lease_timeout_seconds = lease_timeout_seconds
        self.retry_base_seconds = retry_base_seconds
        self.worker_id = worker_id or f"gmail-sync-{uuid4()}"
        self.synchronizer = synchronizer or GmailSynchronizer(session_factory)
        self._stop = asyncio.Event()

    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        while not self._stop.is_set():
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except (SQLAlchemyError, OSError) as exc:
                logger.error(
                    "Gmail sync worker database operation failed exception_type=%s",
                    type(exc).__name__,
                )
            except Exception as exc:
                logger.error(
                    "Gmail sync worker iteration failed exception_type=%s",
                    type(exc).__name__,
                )
            await self._wait_for_next_poll()

    async def run_once(self) -> GmailSyncJob | None:
        async with self.session_factory() as session:
            await recover_interrupted_gmail_sync_jobs(
                session,
                lease_timeout_seconds=self.lease_timeout_seconds,
                retry_base_seconds=self.retry_base_seconds,
            )
            await enqueue_due_reconciliations(session)
            job = await claim_next_gmail_sync_job(session, self.worker_id)
        if job is not None:
            await self._process_with_heartbeat(job)
        return job

    async def _process_with_heartbeat(self, job: GmailSyncJob) -> None:
        processing = asyncio.create_task(
            self._process_job(job),
            name=f"gmail-sync-job-{job.job_id}",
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
                    renewed = await heartbeat_gmail_sync_job(session, job)
                if not renewed:
                    processing.cancel()
                    await asyncio.gather(processing, return_exceptions=True)
                    logger.warning("Gmail sync job lease lost")
                    return
            await processing
        except asyncio.CancelledError:
            if not processing.done():
                processing.cancel()
                await asyncio.gather(processing, return_exceptions=True)
            raise
        except (SQLAlchemyError, OSError) as exc:
            if not processing.done():
                processing.cancel()
                await asyncio.gather(processing, return_exceptions=True)
            logger.error(
                "Gmail sync job persistence failed exception_type=%s",
                type(exc).__name__,
            )
        except Exception as exc:
            if not processing.done():
                processing.cancel()
                await asyncio.gather(processing, return_exceptions=True)
            logger.error(
                "Gmail sync job failed exception_type=%s",
                type(exc).__name__,
            )

    async def _process_job(self, job: GmailSyncJob) -> None:
        try:
            await self.synchronizer.sync_account(
                job.account_id,
                mode=job.mode,
            )
        except GmailSyncError as error:
            async with self.session_factory() as session:
                await fail_gmail_sync_job(
                    session,
                    job,
                    error,
                    retry_base_seconds=self.retry_base_seconds,
                )
            logger.warning(
                "Gmail sync job failed code=%s retryable=%s",
                error.code,
                error.retryable,
            )
        except (SQLAlchemyError, OSError):
            raise
        except Exception as exc:
            error = GmailSyncError("sync_internal_error", retryable=False)
            async with self.session_factory() as session:
                await fail_gmail_sync_job(
                    session,
                    job,
                    error,
                    retry_base_seconds=self.retry_base_seconds,
                )
            logger.error(
                "Gmail sync job failed exception_type=%s",
                type(exc).__name__,
            )
        else:
            async with self.session_factory() as session:
                await complete_gmail_sync_job(session, job)

    async def _wait_for_next_poll(self) -> None:
        try:
            await asyncio.wait_for(
                self._stop.wait(),
                timeout=self.poll_interval_seconds,
            )
        except TimeoutError:
            return
