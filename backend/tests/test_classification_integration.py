import os
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from cryptography.fernet import Fernet
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker

from postgres_test_support import create_isolated_test_engine

TEST_ENV = {
    "POSTGRES_DB": "isolated_test_database",
    "POSTGRES_USER": "isolated_test_user",
    "POSTGRES_PASSWORD": "isolated_test_password",
    "POSTGRES_HOST": "127.0.0.1",
    "POSTGRES_PORT": "1",
    "GOOGLE_OAUTH_CLIENT_ID": "isolated-test-client",
    "GOOGLE_OAUTH_CLIENT_SECRET": "isolated-test-secret",
    "OAUTH_TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode("ascii"),
}

with patch.dict(os.environ, TEST_ENV, clear=False):
    from app.classification import (
        DeadlineType,
        EvidenceSpan,
        ModelClassification,
        Priority,
        ProviderTransientError,
        ResponseRequirement,
    )
    from app.classification_jobs import (
        SyncedGmailMessage,
        claim_next_classification_job,
        persist_synced_gmail_message,
        recover_interrupted_classification_jobs,
    )
    from app.classification_worker import ClassificationWorker
    from app.gmail_sync import GmailSynchronizer
    from app.gmail_sync_worker import (
        claim_next_gmail_sync_job,
        enqueue_due_reconciliations,
        recover_interrupted_gmail_sync_jobs,
    )


class RetryOnceProvider:
    provider_name = "local"
    model_name = "temporary-integration-provider"

    def __init__(self, successful_output):
        self.successful_output = successful_output
        self.calls = 0

    async def generate(self, prompt, json_schema):
        self.calls += 1
        if self.calls == 1:
            raise ProviderTransientError("synthetic transient failure")
        return self.successful_output


class AlwaysTransientProvider:
    provider_name = "local"
    model_name = "temporary-integration-provider"

    async def generate(self, prompt, json_schema):
        raise ProviderTransientError("synthetic transient failure")


class ClassificationPipelineIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.test_engine = create_isolated_test_engine()
        if self.test_engine is None:
            self.skipTest("MESSAGEMIND_TEST_DATABASE_URL is not configured")
        try:
            self.connection = await self.test_engine.connect()
        except SQLAlchemyError:
            await self.test_engine.dispose()
            raise RuntimeError(
                "The configured PostgreSQL test database is unavailable"
            ) from None
        self.transaction = await self.connection.begin()
        try:
            for statement in self._temporary_schema_statements():
                await self.connection.execute(text(statement))
        except Exception:
            await self.transaction.rollback()
            await self.connection.close()
            raise
        self.session_factory = async_sessionmaker(
            bind=self.connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )

    async def asyncTearDown(self):
        if getattr(self, "transaction", None) is not None:
            if self.transaction.is_active:
                await self.transaction.rollback()
        if getattr(self, "connection", None) is not None:
            await self.connection.close()
        if getattr(self, "test_engine", None) is not None:
            await self.test_engine.dispose()

    @staticmethod
    def _temporary_schema_statements():
        return (
            """
            CREATE TEMP TABLE gmail_accounts (
                id UUID PRIMARY KEY,
                encrypted_refresh_token TEXT NOT NULL,
                is_active BOOLEAN NOT NULL DEFAULT TRUE,
                last_synced_at TIMESTAMPTZ,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            """
            CREATE TEMP TABLE gmail_sync_state (
                account_id UUID PRIMARY KEY,
                history_id TEXT,
                initial_backfill_completed BOOLEAN NOT NULL DEFAULT FALSE,
                last_successful_sync_at TIMESTAMPTZ,
                last_reconciliation_at TIMESTAMPTZ,
                last_error TEXT,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            """
            CREATE TEMP TABLE gmail_threads (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                account_id UUID NOT NULL,
                gmail_thread_id TEXT NOT NULL,
                subject TEXT,
                latest_message_at TIMESTAMPTZ,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE (account_id, gmail_thread_id)
            )
            """,
            """
            CREATE TEMP TABLE gmail_messages (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                account_id UUID NOT NULL,
                thread_id UUID NOT NULL,
                gmail_message_id TEXT NOT NULL,
                sender_email TEXT NOT NULL,
                recipient_emails TEXT[] NOT NULL DEFAULT '{}',
                subject TEXT,
                body_text TEXT,
                received_at TIMESTAMPTZ NOT NULL,
                is_sent_by_user BOOLEAN NOT NULL DEFAULT FALSE,
                is_unread BOOLEAN NOT NULL DEFAULT FALSE,
                gmail_labels TEXT[] NOT NULL DEFAULT '{}',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE (account_id, gmail_message_id)
            )
            """,
            """
            CREATE TEMP TABLE message_analysis (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                message_id UUID NOT NULL UNIQUE,
                response_requirement TEXT NOT NULL DEFAULT 'Unclear',
                response_evidence_message_id UUID,
                response_evidence_text TEXT,
                deadline_type TEXT NOT NULL DEFAULT 'None',
                deadline_at TIMESTAMPTZ,
                deadline_timezone TEXT,
                deadline_evidence_message_id UUID,
                deadline_evidence_text TEXT,
                action_required BOOLEAN,
                action_evidence_message_id UUID,
                action_evidence_text TEXT,
                priority TEXT,
                priority_evidence_message_id UUID,
                priority_evidence_text TEXT,
                review_flags TEXT[] NOT NULL DEFAULT '{}',
                classification_source TEXT,
                ai_provider TEXT,
                model_name TEXT,
                classification_confidence NUMERIC(5,4),
                suspicious_for_review BOOLEAN NOT NULL DEFAULT FALSE,
                analyzed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            """
            CREATE TEMP TABLE message_action_states (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                message_id UUID NOT NULL UNIQUE,
                completion_status TEXT NOT NULL DEFAULT 'Open',
                manually_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
                completed_at TIMESTAMPTZ,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            """
            CREATE TEMP TABLE background_jobs (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                job_type TEXT NOT NULL,
                payload JSONB NOT NULL DEFAULT '{}'::JSONB,
                status TEXT NOT NULL DEFAULT 'pending',
                attempts INTEGER NOT NULL DEFAULT 0,
                max_attempts INTEGER NOT NULL DEFAULT 5,
                available_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                locked_at TIMESTAMPTZ,
                locked_by TEXT,
                last_error TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                completed_at TIMESTAMPTZ
            )
            """,
            """
            CREATE UNIQUE INDEX uq_background_jobs_active_classification_message
                ON background_jobs ((payload ->> 'message_id'))
                WHERE job_type = 'classification'
                  AND status IN ('pending', 'processing')
            """,
            """
            CREATE TEMP TABLE processing_errors (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                job_id UUID,
                message_id UUID,
                error_type TEXT NOT NULL,
                error_message TEXT NOT NULL,
                retryable BOOLEAN NOT NULL DEFAULT FALSE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
        )

    async def _store_message(self, body_text="This synthetic message needs review."):
        account_id = uuid4()
        record = SyncedGmailMessage(
            account_id=str(account_id),
            gmail_thread_id=f"thread-{uuid4()}",
            gmail_message_id=f"message-{uuid4()}",
            sender_email="sender@example.test",
            subject="Synthetic integration case",
            body_text=body_text,
            received_at=datetime.now(UTC) - timedelta(minutes=5),
            is_unread=True,
        )
        await self._query(
            """
            INSERT INTO gmail_accounts (id, encrypted_refresh_token)
            VALUES (:account_id, 'encrypted-test-token')
            """,
            {"account_id": account_id},
        )
        async with self.session_factory() as session:
            message_id, job_id = await persist_synced_gmail_message(session, record)
        return record, message_id, job_id

    async def _query(self, statement, parameters=None):
        async with self.session_factory() as session:
            result = await session.execute(text(statement), parameters or {})
            await session.commit()
            return result

    async def test_synced_message_is_enqueued_classified_and_persisted(self):
        _, message_id, job_id = await self._store_message()
        self.assertIsNotNone(job_id)

        worker = ClassificationWorker(
            self.session_factory,
            model_path=None,
            timezone_name="UTC",
            worker_id="integration-worker",
            provider=None,
        )
        claimed = await worker.run_once()
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed.job_id, job_id)

        analysis = (
            await self._query(
                """
                SELECT response_requirement, action_required, priority,
                       classification_source, model_name, suspicious_for_review
                FROM message_analysis
                WHERE message_id = :message_id
                """,
                {"message_id": message_id},
            )
        ).mappings().one()
        self.assertEqual(analysis["response_requirement"], "Unclear")
        self.assertFalse(analysis["action_required"])
        self.assertEqual(analysis["priority"], "LOW")
        self.assertEqual(analysis["classification_source"], "rules")
        self.assertEqual(analysis["model_name"], "rules-fallback-v1")
        self.assertTrue(analysis["suspicious_for_review"])

        job = (
            await self._query(
                "SELECT status, attempts FROM background_jobs WHERE id = :job_id",
                {"job_id": job_id},
            )
        ).mappings().one()
        self.assertEqual(job["status"], "completed")
        self.assertEqual(job["attempts"], 1)

    async def test_gmail_sync_persists_message_and_enqueues_classification(self):
        account_id = uuid4()
        await self._query(
            """
            INSERT INTO gmail_accounts (id, encrypted_refresh_token)
            VALUES (:account_id, 'encrypted-test-token')
            """,
            {"account_id": account_id},
        )

        def encoded_body(value):
            import base64

            return (
                base64.urlsafe_b64encode(value.encode("utf-8"))
                .decode("ascii")
                .rstrip("=")
            )

        gmail_message = {
            "id": "gmail-sync-integration-message",
            "threadId": "gmail-sync-integration-thread",
            "internalDate": "1796256000000",
            "labelIds": ["UNREAD"],
            "payload": {
                "mimeType": "text/plain",
                "headers": [
                    {"name": "From", "value": "sender@example.test"},
                    {"name": "To", "value": "user@example.test"},
                    {"name": "Subject", "value": "Synthetic sync integration"},
                ],
                "body": {"data": encoded_body("Synthetic local sync body")},
            },
        }

        class FakeRequest:
            def __init__(self, value):
                self.value = value

            def execute(self):
                return self.value

        class FakeMessages:
            def list(self, **kwargs):
                return FakeRequest(
                    {"messages": [{"id": gmail_message["id"]}]}
                )

            def get(self, **kwargs):
                return FakeRequest(gmail_message)

        class FakeHistory:
            def list(self, **kwargs):
                return FakeRequest({"historyId": "101", "history": []})

        class FakeUsers:
            def getProfile(self, **kwargs):
                return FakeRequest({"historyId": "100"})

            def messages(self):
                return FakeMessages()

            def history(self):
                return FakeHistory()

        class FakeService:
            def users(self):
                return FakeUsers()

        synchronizer = GmailSynchronizer(
            self.session_factory,
            service_factory=lambda encrypted: FakeService(),
        )
        synced_count = await synchronizer.sync_account(str(account_id))

        self.assertEqual(synced_count, 1)
        stored_message = (
            await self._query(
                """
                SELECT gmail_message_id, body_text, is_unread
                FROM gmail_messages
                WHERE gmail_message_id = :message_id
                """,
                {"message_id": gmail_message["id"]},
            )
        ).mappings().one()
        self.assertEqual(
            stored_message["body_text"],
            "Synthetic local sync body",
        )
        self.assertTrue(stored_message["is_unread"])

        queued_job = (
            await self._query(
                """
                SELECT job_type, payload
                FROM background_jobs
                WHERE job_type = 'classification'
                  AND payload ->> 'message_id' = (
                      SELECT id::text
                      FROM gmail_messages
                      WHERE gmail_message_id = :message_id
                  )
                """,
                {"message_id": gmail_message["id"]},
            )
        ).mappings().one()
        self.assertEqual(queued_job["job_type"], "classification")

        sync_state = (
            await self._query(
                """
                SELECT history_id, initial_backfill_completed,
                       last_error
                FROM gmail_sync_state
                WHERE account_id = :account_id
                """,
                {"account_id": account_id},
            )
        ).mappings().one()
        self.assertEqual(sync_state["history_id"], "101")
        self.assertTrue(sync_state["initial_backfill_completed"])
        self.assertIsNone(sync_state["last_error"])

    async def test_daily_reconciliation_queue_is_idempotent_and_recovers_stale_jobs(self):
        account_id = uuid4()
        await self._query(
            """
            INSERT INTO gmail_accounts (id, encrypted_refresh_token)
            VALUES (:account_id, 'encrypted-test-token')
            """,
            {"account_id": account_id},
        )
        await self._query(
            """
            INSERT INTO gmail_sync_state (
                account_id, history_id, initial_backfill_completed,
                last_reconciliation_at
            )
            VALUES (
                :account_id, '100', TRUE, NOW() - INTERVAL '2 days'
            )
            """,
            {"account_id": account_id},
        )

        async with self.session_factory() as session:
            enqueued = await enqueue_due_reconciliations(session)
        async with self.session_factory() as session:
            duplicate_enqueued = await enqueue_due_reconciliations(session)

        self.assertEqual(enqueued, 1)
        self.assertEqual(duplicate_enqueued, 0)

        async with self.session_factory() as session:
            job = await claim_next_gmail_sync_job(session, "sync-integration")
        self.assertIsNotNone(job)
        self.assertEqual(job.account_id, str(account_id))
        self.assertEqual(job.mode, "reconcile")

        await self._query(
            """
            UPDATE background_jobs
            SET locked_at = NOW() - INTERVAL '1 hour'
            WHERE id = :job_id
            """,
            {"job_id": job.job_id},
        )
        async with self.session_factory() as session:
            recovered = await recover_interrupted_gmail_sync_jobs(
                session,
                lease_timeout_seconds=60,
                retry_base_seconds=1,
            )
        self.assertEqual(recovered, 1)
        recovered_job = (
            await self._query(
                """
                SELECT status, locked_at, locked_by, last_error
                FROM background_jobs
                WHERE id = :job_id
                """,
                {"job_id": job.job_id},
            )
        ).mappings().one()
        self.assertEqual(recovered_job["status"], "pending")
        self.assertIsNone(recovered_job["locked_at"])
        self.assertIsNone(recovered_job["locked_by"])
        self.assertEqual(
            recovered_job["last_error"],
            "gmail_sync_worker_interrupted",
        )
        await self._query(
            """
            UPDATE background_jobs
            SET status = 'dead_letter'
            WHERE id = :job_id
            """,
            {"job_id": job.job_id},
        )
        async with self.session_factory() as session:
            immediate_retry = await enqueue_due_reconciliations(session)
        self.assertEqual(immediate_retry, 0)

    async def test_resync_prevents_duplicate_active_jobs(self):
        record, message_id, first_job_id = await self._store_message()
        async with self.session_factory() as session:
            second_message_id, second_job_id = await persist_synced_gmail_message(
                session,
                record,
            )
        self.assertEqual(second_message_id, message_id)
        self.assertIsNotNone(first_job_id)
        self.assertIsNone(second_job_id)
        active_count = await self._query(
            """
            SELECT COUNT(*) FROM background_jobs
            WHERE job_type = 'classification'
              AND status IN ('pending', 'processing')
              AND payload ->> 'message_id' = :message_id
            """,
            {"message_id": message_id},
        )
        self.assertEqual(active_count.scalar_one(), 1)

        worker = ClassificationWorker(
            self.session_factory,
            model_path=None,
            timezone_name="UTC",
            worker_id="duplicate-test-worker",
        )
        await worker.run_once()
        async with self.session_factory() as session:
            _, completed_job_id = await persist_synced_gmail_message(session, record)
        self.assertIsNone(completed_job_id)
        total_jobs = await self._query(
            """
            SELECT COUNT(*) FROM background_jobs
            WHERE job_type = 'classification'
              AND payload ->> 'message_id' = :message_id
            """,
            {"message_id": message_id},
        )
        self.assertEqual(total_jobs.scalar_one(), 1)

    async def test_interrupted_claim_is_recovered_and_can_complete(self):
        _, message_id, job_id = await self._store_message()
        async with self.session_factory() as session:
            first_claim = await claim_next_classification_job(
                session,
                "interrupted-worker",
            )
        self.assertEqual(first_claim.job_id, job_id)

        await self._query(
            """
            UPDATE background_jobs
            SET locked_at = NOW() - INTERVAL '10 minutes'
            WHERE id = :job_id
            """,
            {"job_id": job_id},
        )
        async with self.session_factory() as session:
            recovered = await recover_interrupted_classification_jobs(
                session,
                lease_timeout_seconds=60,
            )
        self.assertEqual(recovered, 1)
        await self._query(
            """
            UPDATE background_jobs
            SET available_at = NOW() - INTERVAL '1 second'
            WHERE id = :job_id
            """,
            {"job_id": job_id},
        )

        worker = ClassificationWorker(
            self.session_factory,
            model_path=None,
            timezone_name="UTC",
            worker_id="recovery-worker",
        )
        second_claim = await worker.run_once()
        self.assertEqual(second_claim.job_id, job_id)
        self.assertEqual(second_claim.attempts, 2)

        state = (
            await self._query(
                "SELECT status, attempts FROM background_jobs WHERE id = :job_id",
                {"job_id": job_id},
            )
        ).mappings().one()
        self.assertEqual(state["status"], "completed")
        self.assertEqual(state["attempts"], 2)
        error = (
            await self._query(
                """
                SELECT error_type, error_message, retryable
                FROM processing_errors
                WHERE job_id = :job_id
                """,
                {"job_id": job_id},
            )
        ).mappings().one()
        self.assertEqual(error["error_type"], "WorkerInterrupted")
        self.assertTrue(error["retryable"])
        self.assertNotIn("Synthetic integration case", error["error_message"])

    async def test_transient_provider_failure_is_retried_from_database_queue(self):
        body = "Please reply within 20 hours."
        _, message_id, job_id = await self._store_message(body)
        response_text = "Please reply"
        deadline_text = "within 20 hours"
        response_start = body.index(response_text)
        deadline_start = body.index(deadline_text)
        output = ModelClassification(
            response_requirement=ResponseRequirement.REQUIRED,
            response_evidence=EvidenceSpan(
                message_id=message_id,
                start_char=response_start,
                end_char=response_start + len(response_text),
                quote=response_text,
            ),
            deadline_type=DeadlineType.EXPLICIT,
            deadline_evidence=EvidenceSpan(
                message_id=message_id,
                start_char=deadline_start,
                end_char=deadline_start + len(deadline_text),
                quote=deadline_text,
            ),
            action_required=True,
            action_evidence=EvidenceSpan(
                message_id=message_id,
                start_char=response_start,
                end_char=response_start + len(response_text),
                quote=response_text,
            ),
            priority_suggestion=Priority.URGENT,
            priority_evidence=EvidenceSpan(
                message_id=message_id,
                start_char=deadline_start,
                end_char=deadline_start + len(deadline_text),
                quote=deadline_text,
            ),
            confidence=0.95,
            review_flags=[],
        )
        provider = RetryOnceProvider(output.model_dump_json())
        worker = ClassificationWorker(
            self.session_factory,
            model_path=None,
            timezone_name="UTC",
            worker_id="retry-worker",
            provider=provider,
        )

        first_claim = await worker.run_once()
        self.assertEqual(first_claim.job_id, job_id)
        pending = (
            await self._query(
                "SELECT status, attempts FROM background_jobs WHERE id = :job_id",
                {"job_id": job_id},
            )
        ).mappings().one()
        self.assertEqual(pending["status"], "pending")
        self.assertEqual(pending["attempts"], 1)

        await self._query(
            """
            UPDATE background_jobs
            SET available_at = NOW() - INTERVAL '1 second'
            WHERE id = :job_id
            """,
            {"job_id": job_id},
        )
        second_claim = await worker.run_once()
        self.assertEqual(second_claim.attempts, 2)
        self.assertEqual(provider.calls, 2)

        saved = (
            await self._query(
                """
                SELECT response_requirement, deadline_type, priority,
                       classification_source
                FROM message_analysis
                WHERE message_id = :message_id
                """,
                {"message_id": message_id},
            )
        ).mappings().one()
        self.assertEqual(saved["response_requirement"], "Required")
        self.assertEqual(saved["deadline_type"], "Explicit")
        self.assertEqual(saved["priority"], "URGENT")
        self.assertEqual(saved["classification_source"], "local")

        error = (
            await self._query(
                "SELECT error_message, retryable FROM processing_errors WHERE job_id = :job_id",
                {"job_id": job_id},
            )
        ).mappings().one()
        self.assertEqual(error["error_message"], "Classification attempt failed.")
        self.assertTrue(error["retryable"])

    async def test_retry_exhaustion_records_dead_letter_without_reenqueue_loop(self):
        _, message_id, job_id = await self._store_message(
            "This synthetic message requires model interpretation."
        )
        worker = ClassificationWorker(
            self.session_factory,
            model_path=None,
            timezone_name="UTC",
            worker_id="exhausted-worker",
            provider=AlwaysTransientProvider(),
            retry_base_seconds=1,
        )
        for attempt in range(5):
            claimed = await worker.run_once()
            self.assertEqual(claimed.job_id, job_id)
            if attempt < 4:
                await self._query(
                    """
                    UPDATE background_jobs
                    SET available_at = NOW() - INTERVAL '1 second'
                    WHERE id = :job_id
                    """,
                    {"job_id": job_id},
                )

        terminal = (
            await self._query(
                "SELECT status, attempts FROM background_jobs WHERE id = :job_id",
                {"job_id": job_id},
            )
        ).mappings().one()
        self.assertEqual(terminal["status"], "dead_letter")
        self.assertEqual(terminal["attempts"], 5)

        errors = await self._query(
            "SELECT COUNT(*) FROM processing_errors WHERE job_id = :job_id",
            {"job_id": job_id},
        )
        self.assertEqual(errors.scalar_one(), 5)

        self.assertIsNone(await worker.run_once())
        total_jobs = await self._query(
            """
            SELECT COUNT(*) FROM background_jobs
            WHERE job_type = 'classification'
              AND payload ->> 'message_id' = :message_id
            """,
            {"message_id": message_id},
        )
        self.assertEqual(total_jobs.scalar_one(), 1)


if __name__ == "__main__":
    unittest.main()
