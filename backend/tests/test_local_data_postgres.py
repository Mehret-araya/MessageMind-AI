import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from cryptography.fernet import Fernet
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker

from postgres_test_support import (
    TEST_DATABASE_URL_ENV,
    create_isolated_test_engine,
    isolated_test_database_url,
)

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
    from app.classification import DeadLetter
    from app.classification_jobs import (
        ClassificationJob,
        claim_next_classification_job,
        enqueue_classification_job,
        record_classification_failure,
    )
    from app.gmail_sync import GmailSyncError
    from app.gmail_sync_worker import (
        GmailSyncJob,
        claim_next_gmail_sync_job,
        enqueue_due_reconciliations,
        enqueue_gmail_sync_job,
        fail_gmail_sync_job,
    )
    from app.local_data import delete_local_gmail_data


class PostgresTestDatabaseConfigurationTests(unittest.TestCase):
    def test_requires_an_explicit_loopback_test_database(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(TEST_DATABASE_URL_ENV, None)
            self.assertIsNone(isolated_test_database_url())

        unsafe_urls = (
            "postgresql+asyncpg://test:password@example.com/mail_test",
            "postgresql+asyncpg://test:password@127.0.0.1/mail",
            "postgresql://test:password@127.0.0.1/mail_test",
        )
        for unsafe_url in unsafe_urls:
            with self.subTest(url=unsafe_url):
                with patch.dict(
                    os.environ,
                    {TEST_DATABASE_URL_ENV: unsafe_url},
                    clear=False,
                ):
                    with self.assertRaises(RuntimeError):
                        isolated_test_database_url()


class LocalGmailDataPostgresIntegrationTests(unittest.IsolatedAsyncioTestCase):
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
        self.schema = f"mm_delete_test_{uuid4().hex}"
        try:
            await self.connection.execute(text(f'CREATE SCHEMA "{self.schema}"'))
            await self.connection.execute(
                text(f'SET LOCAL search_path TO "{self.schema}"')
            )
            for statement in self._schema_statements():
                await self.connection.execute(text(statement))
        except Exception:
            await self.transaction.rollback()
            await self.connection.close()
            await self.test_engine.dispose()
            raise

        self.session_factory = async_sessionmaker(
            bind=self.connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        self.key = Fernet.generate_key()
        self.encrypted_token = Fernet(self.key).encrypt(
            b"synthetic-refresh-token"
        ).decode("ascii")
        self.account_id = uuid4()
        self.other_account_id = uuid4()
        self.thread_id = uuid4()
        self.other_thread_id = uuid4()
        self.message_id = uuid4()
        self.other_message_id = uuid4()
        self.sync_job_id = uuid4()
        self.pending_sync_job_id = uuid4()
        self.classification_job_id = uuid4()
        self.other_sync_job_id = uuid4()
        self.other_classification_job_id = uuid4()
        await self._seed_data()

    async def asyncTearDown(self):
        if getattr(self, "transaction", None) is not None:
            if self.transaction.is_active:
                await self.transaction.rollback()
        if getattr(self, "connection", None) is not None:
            await self.connection.close()
        if getattr(self, "test_engine", None) is not None:
            await self.test_engine.dispose()

    @staticmethod
    def _schema_statements():
        return (
            """
            CREATE TABLE gmail_accounts (
                id UUID PRIMARY KEY,
                email_address TEXT NOT NULL UNIQUE,
                encrypted_refresh_token TEXT NOT NULL,
                connected_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                last_synced_at TIMESTAMPTZ,
                is_active BOOLEAN NOT NULL DEFAULT TRUE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            """
            CREATE TABLE gmail_threads (
                id UUID PRIMARY KEY,
                account_id UUID NOT NULL
                    REFERENCES gmail_accounts(id) ON DELETE CASCADE,
                gmail_thread_id TEXT NOT NULL,
                subject TEXT,
                latest_message_at TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE (account_id, gmail_thread_id),
                UNIQUE (account_id, id)
            )
            """,
            """
            CREATE TABLE gmail_messages (
                id UUID PRIMARY KEY,
                account_id UUID NOT NULL
                    REFERENCES gmail_accounts(id) ON DELETE CASCADE,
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
                CONSTRAINT fk_messages_thread
                    FOREIGN KEY (account_id, thread_id)
                    REFERENCES gmail_threads(account_id, id)
                    ON DELETE CASCADE,
                UNIQUE (account_id, gmail_message_id)
            )
            """,
            """
            CREATE TABLE message_analysis (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                message_id UUID NOT NULL UNIQUE
                    REFERENCES gmail_messages(id) ON DELETE CASCADE,
                response_requirement TEXT NOT NULL DEFAULT 'Unclear',
                deadline_type TEXT NOT NULL DEFAULT 'None',
                deadline_at TIMESTAMPTZ,
                deadline_timezone TEXT,
                deadline_evidence_message_id UUID
                    REFERENCES gmail_messages(id) ON DELETE SET NULL,
                deadline_evidence_text TEXT,
                priority TEXT,
                action_required BOOLEAN,
                response_evidence_message_id UUID
                    REFERENCES gmail_messages(id) ON DELETE SET NULL,
                response_evidence_text TEXT,
                action_evidence_message_id UUID
                    REFERENCES gmail_messages(id) ON DELETE SET NULL,
                action_evidence_text TEXT,
                priority_evidence_message_id UUID
                    REFERENCES gmail_messages(id) ON DELETE SET NULL,
                priority_evidence_text TEXT,
                review_flags TEXT[] NOT NULL DEFAULT '{}',
                classification_source TEXT,
                analyzed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            """
            CREATE TABLE message_action_states (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                message_id UUID NOT NULL UNIQUE
                    REFERENCES gmail_messages(id) ON DELETE CASCADE,
                completion_status TEXT NOT NULL DEFAULT 'Open',
                manually_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
                completed_at TIMESTAMPTZ,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            """
            CREATE TABLE gmail_sync_state (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                account_id UUID NOT NULL UNIQUE
                    REFERENCES gmail_accounts(id) ON DELETE CASCADE,
                history_id TEXT,
                initial_backfill_completed BOOLEAN NOT NULL DEFAULT FALSE,
                last_successful_sync_at TIMESTAMPTZ,
                last_reconciliation_at TIMESTAMPTZ,
                last_error TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            """
            CREATE TABLE background_jobs (
                id UUID PRIMARY KEY,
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
            CREATE TABLE processing_errors (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                job_id UUID REFERENCES background_jobs(id) ON DELETE SET NULL,
                message_id UUID REFERENCES gmail_messages(id) ON DELETE SET NULL,
                error_type TEXT NOT NULL,
                error_message TEXT NOT NULL,
                retryable BOOLEAN NOT NULL DEFAULT FALSE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            """
            CREATE TABLE user_corrections (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                message_id UUID NOT NULL
                    REFERENCES gmail_messages(id) ON DELETE CASCADE,
                field_name TEXT NOT NULL,
                original_value JSONB,
                corrected_value JSONB NOT NULL,
                correction_reason TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            """
            CREATE TABLE ai_usage_events (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                message_id UUID REFERENCES gmail_messages(id) ON DELETE SET NULL,
                provider TEXT NOT NULL,
                model_name TEXT NOT NULL,
                input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                cost_usd NUMERIC(12, 8) NOT NULL DEFAULT 0,
                processing_time_ms INTEGER,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            """
            CREATE TABLE vip_senders (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                account_id UUID NOT NULL
                    REFERENCES gmail_accounts(id) ON DELETE CASCADE,
                sender_email TEXT NOT NULL,
                category TEXT NOT NULL,
                notes TEXT,
                is_active BOOLEAN NOT NULL DEFAULT TRUE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE (account_id, sender_email)
            )
            """,
            """
            CREATE UNIQUE INDEX uq_background_jobs_active_classification_message
            ON background_jobs ((payload ->> 'message_id'))
            WHERE job_type = 'classification'
              AND status IN ('pending', 'processing')
            """,
        )

    async def _seed_data(self):
        async with self.session_factory() as session:
            await session.execute(
                text(
                    """
                    INSERT INTO gmail_accounts (
                        id, email_address, encrypted_refresh_token, last_synced_at
                    )
                    VALUES
                        (:account_id, 'target@example.test', :token, NOW()),
                        (:other_account_id, 'unrelated@example.test', 'other-token', NOW())
                    """
                ),
                {
                    "account_id": self.account_id,
                    "other_account_id": self.other_account_id,
                    "token": self.encrypted_token,
                },
            )
            await session.execute(
                text(
                    """
                    INSERT INTO gmail_threads (
                        id, account_id, gmail_thread_id, subject
                    )
                    VALUES
                        (:thread_id, :account_id, 'target-thread', 'Target subject'),
                        (:other_thread_id, :other_account_id, 'other-thread', 'Other subject')
                    """
                ),
                {
                    "thread_id": self.thread_id,
                    "account_id": self.account_id,
                    "other_thread_id": self.other_thread_id,
                    "other_account_id": self.other_account_id,
                },
            )
            await session.execute(
                text(
                    """
                    INSERT INTO gmail_messages (
                        id, account_id, thread_id, gmail_message_id,
                        sender_email, subject, body_text, received_at
                    )
                    VALUES
                        (:message_id, :account_id, :thread_id, 'target-message',
                         'sender@example.test', 'Target subject',
                         'synthetic private body', NOW()),
                        (:other_message_id, :other_account_id, :other_thread_id,
                         'other-message', 'other@example.test', 'Other subject',
                         'unrelated body', NOW())
                    """
                ),
                {
                    "message_id": self.message_id,
                    "account_id": self.account_id,
                    "thread_id": self.thread_id,
                    "other_message_id": self.other_message_id,
                    "other_account_id": self.other_account_id,
                    "other_thread_id": self.other_thread_id,
                },
            )
            await session.execute(
                text(
                    """
                    INSERT INTO message_analysis (
                        message_id, deadline_type, deadline_at,
                        deadline_evidence_message_id, deadline_evidence_text,
                        response_evidence_message_id, response_evidence_text,
                        action_evidence_message_id, action_evidence_text,
                        priority_evidence_message_id, priority_evidence_text
                    )
                    VALUES
                        (:message_id, 'Explicit', NOW(), :other_message_id,
                         'other evidence', :other_message_id, 'other evidence',
                         :other_message_id, 'other evidence',
                         :other_message_id, 'other evidence'),
                        (:other_message_id, 'Explicit', NOW(), :message_id,
                         'target evidence', :message_id, 'target evidence',
                         :message_id, 'target evidence',
                         :message_id, 'target evidence')
                    """
                ),
                {
                    "message_id": self.message_id,
                    "other_message_id": self.other_message_id,
                },
            )
            await session.execute(
                text(
                    """
                    INSERT INTO message_action_states (message_id)
                    VALUES (:message_id), (:other_message_id)
                    """
                ),
                {
                    "message_id": self.message_id,
                    "other_message_id": self.other_message_id,
                },
            )
            await session.execute(
                text(
                    """
                    INSERT INTO user_corrections (
                        message_id, field_name, corrected_value
                    )
                    VALUES
                        (:message_id, 'completion_status', '"Done"'::jsonb),
                        (:other_message_id, 'completion_status', '"Open"'::jsonb)
                    """
                ),
                {
                    "message_id": self.message_id,
                    "other_message_id": self.other_message_id,
                },
            )
            await session.execute(
                text(
                    """
                    INSERT INTO gmail_sync_state (account_id, history_id)
                    VALUES (:account_id, 'target-history'),
                           (:other_account_id, 'other-history')
                    """
                ),
                {
                    "account_id": self.account_id,
                    "other_account_id": self.other_account_id,
                },
            )
            await session.execute(
                text(
                    """
                    INSERT INTO background_jobs (
                        id, job_type, payload, status, locked_by
                    )
                    VALUES
                        (:sync_job_id, 'gmail_sync',
                         jsonb_build_object('account_id', CAST(:account_id AS text)),
                         'processing', 'sync-worker'),
                        (:pending_sync_job_id, 'gmail_sync',
                         jsonb_build_object('account_id', CAST(:account_id AS text)),
                         'pending', NULL),
                        (:classification_job_id, 'classification',
                         jsonb_build_object('message_id', CAST(:message_id AS text)),
                         'pending', NULL),
                        (:other_sync_job_id, 'gmail_sync',
                         jsonb_build_object('account_id', CAST(:other_account_id AS text)),
                         'completed', NULL),
                        (:other_classification_job_id, 'classification',
                         jsonb_build_object('message_id', CAST(:other_message_id AS text)),
                         'completed', NULL)
                    """
                ),
                {
                    "sync_job_id": self.sync_job_id,
                    "account_id": str(self.account_id),
                    "pending_sync_job_id": self.pending_sync_job_id,
                    "classification_job_id": self.classification_job_id,
                    "message_id": str(self.message_id),
                    "other_sync_job_id": self.other_sync_job_id,
                    "other_account_id": str(self.other_account_id),
                    "other_classification_job_id": self.other_classification_job_id,
                    "other_message_id": str(self.other_message_id),
                },
            )
            await session.execute(
                text(
                    """
                    INSERT INTO processing_errors (
                        job_id, message_id, error_type, error_message
                    )
                    VALUES
                        (:sync_job_id, NULL, 'SyncFailure', 'Synthetic sync failure'),
                        (:classification_job_id, :message_id,
                         'ClassificationFailure', 'Synthetic classification failure'),
                        (:other_classification_job_id, :other_message_id,
                         'OtherFailure', 'Unrelated synthetic failure')
                    """
                ),
                {
                    "sync_job_id": self.sync_job_id,
                    "classification_job_id": self.classification_job_id,
                    "message_id": self.message_id,
                    "other_classification_job_id": self.other_classification_job_id,
                    "other_message_id": self.other_message_id,
                },
            )
            await session.execute(
                text(
                    """
                    INSERT INTO ai_usage_events (
                        message_id, provider, model_name
                    )
                    VALUES
                        (:message_id, 'local', 'test-model'),
                        (:other_message_id, 'local', 'test-model')
                    """
                ),
                {
                    "message_id": self.message_id,
                    "other_message_id": self.other_message_id,
                },
            )
            await session.execute(
                text(
                    """
                    INSERT INTO vip_senders (
                        account_id, sender_email, category
                    )
                    VALUES
                        (:account_id, 'target-vip@example.test', 'personal'),
                        (:other_account_id, 'other-vip@example.test', 'work')
                    """
                ),
                {
                    "account_id": self.account_id,
                    "other_account_id": self.other_account_id,
                },
            )
            await session.commit()

    async def _query(self, statement, parameters=None):
        async with self.session_factory() as session:
            result = await session.execute(text(statement), parameters or {})
            rows = result.mappings().all()
            await session.commit()
            return rows

    async def _execute(self, statement, parameters=None):
        async with self.session_factory() as session:
            result = await session.execute(text(statement), parameters or {})
            await session.commit()
            return result

    async def test_deletes_account_data_and_preserves_account_token_and_other_account(self):
        async with self.session_factory() as session:
            await delete_local_gmail_data(session, self.account_id)

        accounts = await self._query(
            """
            SELECT id, encrypted_refresh_token, is_active, last_synced_at
            FROM gmail_accounts
            ORDER BY email_address
            """
        )
        self.assertEqual(len(accounts), 2)
        target = next(row for row in accounts if row["id"] == self.account_id)
        unrelated = next(row for row in accounts if row["id"] == self.other_account_id)
        self.assertEqual(target["encrypted_refresh_token"], self.encrypted_token)
        self.assertEqual(
            Fernet(self.key).decrypt(target["encrypted_refresh_token"].encode()),
            b"synthetic-refresh-token",
        )
        self.assertFalse(target["is_active"])
        self.assertIsNone(target["last_synced_at"])
        self.assertTrue(unrelated["is_active"])
        self.assertIsNotNone(unrelated["last_synced_at"])

        for table in (
            "gmail_messages",
            "gmail_threads",
            "message_analysis",
            "message_action_states",
            "user_corrections",
            "gmail_sync_state",
            "processing_errors",
            "ai_usage_events",
            "vip_senders",
        ):
            account_column = (
                "account_id"
                if table
                in {
                    "gmail_messages",
                    "gmail_threads",
                    "gmail_sync_state",
                    "vip_senders",
                }
                else "message_id"
            )
            condition = (
                f"{account_column} = :account_id"
                if account_column == "account_id"
                else f"{account_column} = :message_id"
            )
            result = await self._query(
                f"SELECT COUNT(*) AS count FROM {table} WHERE {condition}",
                {
                    "account_id": self.account_id,
                    "message_id": self.message_id,
                },
            )
            self.assertEqual(result[0]["count"], 0, table)

        unrelated_rows = {
            "gmail_messages": ("account_id", self.other_account_id),
            "gmail_threads": ("account_id", self.other_account_id),
            "message_analysis": ("message_id", self.other_message_id),
            "message_action_states": ("message_id", self.other_message_id),
            "user_corrections": ("message_id", self.other_message_id),
            "gmail_sync_state": ("account_id", self.other_account_id),
            "processing_errors": ("message_id", self.other_message_id),
            "ai_usage_events": ("message_id", self.other_message_id),
            "vip_senders": ("account_id", self.other_account_id),
        }
        for table, (column, identifier) in unrelated_rows.items():
            rows = await self._query(
                f"SELECT COUNT(*) AS count FROM {table} WHERE {column} = :identifier",
                {"identifier": identifier},
            )
            self.assertEqual(rows[0]["count"], 1, table)

        remaining_jobs = await self._query(
            "SELECT id FROM background_jobs ORDER BY id"
        )
        self.assertEqual(
            {row["id"] for row in remaining_jobs},
            {self.other_sync_job_id, self.other_classification_job_id},
        )
        self.assertEqual(
            await self._query("SELECT COUNT(*) AS count FROM processing_errors"),
            [{"count": 1}],
        )
        remaining_analysis = await self._query(
            """
            SELECT deadline_evidence_message_id, deadline_evidence_text,
                   response_evidence_message_id, response_evidence_text,
                   action_evidence_message_id, action_evidence_text,
                   priority_evidence_message_id, priority_evidence_text
            FROM message_analysis
            WHERE message_id = :message_id
            """,
            {"message_id": self.other_message_id},
        )
        self.assertEqual(len(remaining_analysis), 1)
        self.assertTrue(
            all(value is None for value in remaining_analysis[0].values())
        )
        self.assertEqual(
            await self._query(
                "SELECT body_text FROM gmail_messages WHERE id = :message_id",
                {"message_id": self.other_message_id},
            ),
            [{"body_text": "unrelated body"}],
        )

    async def test_foreign_keys_enforce_thread_and_cascade_rules(self):
        constraints = await self._query(
            """
            SELECT constraint_row.conname, constraint_row.confdeltype
            FROM pg_constraint AS constraint_row
            WHERE constraint_row.connamespace = current_schema()::regnamespace
              AND constraint_row.contype = 'f'
            """
        )
        delete_actions = {
            row["conname"]: (
                row["confdeltype"].decode()
                if isinstance(row["confdeltype"], bytes)
                else row["confdeltype"]
            )
            for row in constraints
        }
        self.assertEqual(delete_actions["fk_messages_thread"], "c")
        self.assertIn("message_analysis_message_id_fkey", delete_actions)
        self.assertIn("message_action_states_message_id_fkey", delete_actions)
        self.assertIn("user_corrections_message_id_fkey", delete_actions)
        self.assertIn("message_analysis_deadline_evidence_message_id_fkey", delete_actions)
        self.assertEqual(
            delete_actions["message_analysis_deadline_evidence_message_id_fkey"],
            "n",
        )

        with self.assertRaises(IntegrityError):
            async with self.session_factory() as session:
                await session.execute(
                    text(
                        """
                        INSERT INTO gmail_messages (
                            id, account_id, thread_id, gmail_message_id,
                            sender_email, received_at
                        )
                        VALUES (
                            :message_id, :account_id, :missing_thread_id,
                            'orphan-message', 'sender@example.test', NOW()
                        )
                        """
                    ),
                    {
                        "message_id": uuid4(),
                        "account_id": self.account_id,
                        "missing_thread_id": uuid4(),
                    },
                )
                await session.commit()

    async def test_database_failure_rolls_back_every_deletion_change(self):
        await self._execute(
            """
            CREATE FUNCTION reject_vip_delete() RETURNS trigger AS $$
            BEGIN
                RAISE EXCEPTION 'synthetic deletion failure';
            END;
            $$ LANGUAGE plpgsql
            """
        )
        await self._execute(
            """
            CREATE TRIGGER reject_vip_delete_trigger
            BEFORE DELETE ON vip_senders
            FOR EACH ROW EXECUTE FUNCTION reject_vip_delete()
            """
        )

        with self.assertRaises(SQLAlchemyError):
            async with self.session_factory() as session:
                await delete_local_gmail_data(session, self.account_id)

        account = await self._query(
            """
            SELECT is_active, encrypted_refresh_token, last_synced_at
            FROM gmail_accounts WHERE id = :account_id
            """,
            {"account_id": self.account_id},
        )
        self.assertTrue(account[0]["is_active"])
        self.assertEqual(account[0]["encrypted_refresh_token"], self.encrypted_token)
        self.assertIsNotNone(account[0]["last_synced_at"])
        expected_counts = {
            "gmail_messages": 2,
            "gmail_threads": 2,
            "message_analysis": 2,
            "message_action_states": 2,
            "user_corrections": 2,
            "gmail_sync_state": 2,
            "background_jobs": 5,
            "processing_errors": 3,
            "ai_usage_events": 2,
            "vip_senders": 2,
        }
        for table, expected_count in expected_counts.items():
            rows = await self._query(f"SELECT COUNT(*) AS count FROM {table}")
            self.assertEqual(rows[0]["count"], expected_count, table)

    async def test_deleted_jobs_cannot_be_claimed_recreated_or_failed_by_workers(self):
        async with self.session_factory() as session:
            await delete_local_gmail_data(session, self.account_id)

        async with self.session_factory() as session:
            self.assertIsNone(
                await claim_next_gmail_sync_job(session, "sync-worker-after-delete")
            )
        async with self.session_factory() as session:
            self.assertIsNone(
                await claim_next_classification_job(
                    session, "classification-worker-after-delete"
                )
            )
        async with self.session_factory() as session:
            self.assertIsNone(
                await enqueue_gmail_sync_job(session, str(self.account_id))
            )
        async with self.session_factory() as session:
            self.assertEqual(await enqueue_due_reconciliations(session), 0)
        async with self.session_factory() as session:
            self.assertIsNone(
                await enqueue_classification_job(session, str(self.message_id))
            )

        async with self.session_factory() as session:
            await fail_gmail_sync_job(
                session,
                GmailSyncJob(
                    job_id=str(self.sync_job_id),
                    account_id=str(self.account_id),
                    mode="manual",
                    attempts=1,
                    max_attempts=5,
                    worker_id="sync-worker",
                ),
                GmailSyncError("synthetic_failure", retryable=True),
            )
        async with self.session_factory() as session:
            self.assertFalse(
                await record_classification_failure(
                    session,
                    ClassificationJob(
                        job_id=str(self.classification_job_id),
                        payload={"message_id": str(self.message_id)},
                        attempts=1,
                        max_attempts=5,
                        worker_id="classification-worker",
                    ),
                    DeadLetter(
                        message_id=str(self.message_id),
                        attempts=1,
                        error_type="SyntheticFailure",
                        retryable=True,
                    ),
                )
            )

        self.assertEqual(
            await self._query("SELECT COUNT(*) AS count FROM background_jobs"),
            [{"count": 2}],
        )
        self.assertEqual(
            await self._query("SELECT COUNT(*) AS count FROM processing_errors"),
            [{"count": 1}],
        )

    async def test_repeated_deletion_is_safe_and_preserves_account_credentials(self):
        async with self.session_factory() as session:
            await delete_local_gmail_data(session, self.account_id)
        async with self.session_factory() as session:
            await delete_local_gmail_data(session, self.account_id)

        account = await self._query(
            """
            SELECT encrypted_refresh_token, is_active, last_synced_at
            FROM gmail_accounts WHERE id = :account_id
            """,
            {"account_id": self.account_id},
        )
        self.assertEqual(len(account), 1)
        self.assertEqual(account[0]["encrypted_refresh_token"], self.encrypted_token)
        self.assertFalse(account[0]["is_active"])
        self.assertIsNone(account[0]["last_synced_at"])
        self.assertEqual(
            await self._query(
                "SELECT COUNT(*) AS count FROM gmail_messages WHERE account_id = :account_id",
                {"account_id": self.account_id},
            ),
            [{"count": 0}],
        )
