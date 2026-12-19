import base64
import json
import os
import unittest
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import httplib2
from cryptography.fernet import Fernet
from googleapiclient.errors import HttpError
from fastapi.testclient import TestClient

TEST_ENV = {
    "POSTGRES_DB": "test_database",
    "POSTGRES_USER": "test_user",
    "POSTGRES_PASSWORD": "test_password",
    "POSTGRES_HOST": "localhost",
    "POSTGRES_PORT": "5432",
    "GOOGLE_OAUTH_CLIENT_ID": "test-client.apps.googleusercontent.com",
    "GOOGLE_OAUTH_CLIENT_SECRET": "test-client-secret",
    "OAUTH_TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode("ascii"),
}

with patch.dict(os.environ, TEST_ENV, clear=False):
    from app import gmail_sync, main
    from app.gmail_sync_worker import (
        GmailSyncJob,
        GmailSyncWorker,
        enqueue_gmail_sync_job,
        fail_gmail_sync_job,
        gmail_sync_status,
        retry_delay_seconds,
    )
    from app.gmail_sync import GmailSyncError, GmailSynchronizer


def encode_body(value):
    return base64.urlsafe_b64encode(value.encode("utf-8")).decode("ascii").rstrip("=")


def message_payload(
    message_id,
    *,
    labels=None,
    sender="Sender <sender@example.test>",
    body="Message body",
):
    return {
        "id": message_id,
        "threadId": f"thread-{message_id}",
        "internalDate": "1796256000000",
        "labelIds": labels or [],
        "payload": {
            "mimeType": "text/plain",
            "headers": [
                {"name": "From", "value": sender},
                {"name": "To", "value": "User <user@example.test>"},
                {"name": "Subject", "value": "A test message"},
            ],
            "body": {"data": encode_body(body)},
        },
    }


class FakeRequest:
    def __init__(self, value=None, error=None):
        self.value = value
        self.error = error

    def execute(self):
        if self.error is not None:
            raise self.error
        return self.value


class FakeMessages:
    def __init__(self, service):
        self.service = service

    def list(self, **kwargs):
        self.service.calls.append(("messages.list", kwargs))
        return FakeRequest(self.service.list_pages.get(kwargs.get("pageToken")))

    def get(self, **kwargs):
        self.service.calls.append(("messages.get", kwargs))
        message_id = kwargs["id"]
        response = self.service.messages.get(message_id)
        if isinstance(response, Exception):
            return FakeRequest(error=response)
        return FakeRequest(response)


class FakeHistory:
    def __init__(self, service):
        self.service = service

    def list(self, **kwargs):
        self.service.calls.append(("history.list", kwargs))
        key = (kwargs["startHistoryId"], kwargs.get("pageToken"))
        response = self.service.history_pages.get(key)
        if isinstance(response, Exception):
            return FakeRequest(error=response)
        return FakeRequest(response)


class FakeUsers:
    def __init__(self, service):
        self.service = service

    def getProfile(self, **kwargs):
        self.service.calls.append(("users.getProfile", kwargs))
        return FakeRequest(self.service.profile)

    def messages(self):
        return FakeMessages(self.service)

    def history(self):
        return FakeHistory(self.service)


class FakeGmailService:
    def __init__(
        self,
        *,
        messages=None,
        list_pages=None,
        history_pages=None,
        profile=None,
    ):
        self.messages = messages or {}
        self.list_pages = list_pages or {}
        self.history_pages = history_pages or {}
        self.profile = profile or {"historyId": "100"}
        self.calls = []

    def users(self):
        return FakeUsers(self)


class FakeMappingResult:
    def __init__(self, rows=()):
        self.rows = list(rows)

    def mappings(self):
        return self

    def first(self):
        return self.rows[0] if self.rows else None

    def all(self):
        return self.rows


class FakeDatabaseSession:
    def __init__(self, *, account, state):
        self.account = account
        self.state = state
        self.statements = []
        self.commits = 0
        self.rollbacks = 0

    async def execute(self, statement, parameters=None):
        statement_text = str(statement)
        self.statements.append((statement_text, parameters or {}))
        if "SELECT encrypted_refresh_token" in statement_text:
            return FakeMappingResult([self.account])
        if "FROM gmail_accounts" in statement_text and "SELECT id" in statement_text:
            return FakeMappingResult([{"id": self.account["id"]}])
        if "SELECT history_id, initial_backfill_completed" in statement_text:
            return FakeMappingResult([self.state])
        if "UPDATE gmail_sync_state" in statement_text:
            self.state.update(
                {
                    "history_id": parameters["history_id"],
                    "initial_backfill_completed": parameters[
                        "initial_backfill_completed"
                    ],
                    "last_error": None,
                }
            )
        return FakeMappingResult()

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1


class FakeSessionContext:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, exc_type, exc_value, traceback):
        return False


class FakeSessionFactory:
    def __init__(self, session):
        self.session = session

    def __call__(self):
        return FakeSessionContext(self.session)


def make_http_error(status_code, reason=None):
    content = b"synthetic response detail"
    if reason is not None:
        content = json.dumps({
            "error": {
                "code": status_code,
                "message": "PRIVATE GOOGLE RESPONSE MESSAGE",
                "errors": [{
                    "reason": reason,
                    "message": "PRIVATE GOOGLE DETAIL",
                }],
            },
        }).encode("utf-8")
    return HttpError(
        httplib2.Response({"status": str(status_code)}),
        content,
    )


class GmailMessageParsingTests(unittest.TestCase):
    def test_extracts_headers_body_labels_and_sent_status(self):
        message = gmail_sync.normalize_gmail_message(
            message_payload(
                "message-1",
                labels=["SENT", "UNREAD"],
                body="Sent body",
            ),
            account_id=str(uuid4()),
        )

        self.assertEqual(message.sender_email, "sender@example.test")
        self.assertEqual(message.recipient_emails, ["user@example.test"])
        self.assertEqual(message.body_text, "Sent body")
        self.assertTrue(message.is_sent_by_user)
        self.assertTrue(message.is_unread)
        self.assertEqual(message.gmail_labels, ["SENT", "UNREAD"])

    def test_prefers_plain_text_and_ignores_attachment_and_script_content(self):
        payload = {
            "id": "message-html",
            "threadId": "thread-html",
            "internalDate": "1796256000000",
            "labelIds": [],
            "payload": {
                "mimeType": "multipart/mixed",
                "headers": [
                    {"name": "From", "value": "sender@example.test"},
                    {"name": "Subject", "value": "Encoded content"},
                ],
                "parts": [
                    {
                        "mimeType": "multipart/alternative",
                        "parts": [
                            {
                                "mimeType": "text/plain",
                                "body": {"data": encode_body("Plain message")},
                            },
                            {
                                "mimeType": "text/html",
                                "body": {
                                    "data": encode_body(
                                        "<p>HTML message</p><script>hidden</script>"
                                    )
                                },
                            },
                        ],
                    },
                    {
                        "mimeType": "text/plain",
                        "filename": "attachment.txt",
                        "body": {"data": encode_body("Attachment body")},
                    },
                ],
            },
        }

        normalized = gmail_sync.normalize_gmail_message(
            payload,
            account_id=str(uuid4()),
        )

        self.assertEqual(normalized.body_text, "Plain message")
        self.assertNotIn("Attachment", normalized.body_text)
        self.assertNotIn("hidden", normalized.body_text)

    def test_invalid_message_is_rejected_without_echoing_content(self):
        with self.assertRaises(GmailSyncError) as raised:
            gmail_sync.normalize_gmail_message(
                {
                    "id": "private-message-id",
                    "payload": {"headers": []},
                },
                account_id=str(uuid4()),
            )

        self.assertEqual(raised.exception.code, "invalid_gmail_message")
        self.assertNotIn("private-message-id", str(raised.exception))


class GmailServiceConstructionTests(unittest.TestCase):
    def test_uses_encrypted_refresh_token_and_readonly_credentials(self):
        service = object()
        credentials = object()
        with patch(
            "app.gmail_sync.refresh_credentials",
            return_value=credentials,
        ) as refresh, patch(
            "app.gmail_sync.build",
            return_value=service,
        ) as build:
            result = gmail_sync.build_gmail_service("encrypted-refresh-token")

        refresh.assert_called_once_with("encrypted-refresh-token")
        self.assertIs(result, service)
        self.assertEqual(build.call_args.args[:2], ("gmail", "v1"))
        self.assertIs(build.call_args.kwargs["credentials"], credentials)
        self.assertFalse(build.call_args.kwargs["cache_discovery"])


class GmailSynchronizerTests(unittest.IsolatedAsyncioTestCase):
    account_id = str(uuid4())

    def make_sync(self, service, *, initial=False, history_id=None):
        account = {
            "id": UUID(self.account_id),
            "encrypted_refresh_token": "encrypted-refresh-token",
        }
        state = {
            "history_id": history_id,
            "initial_backfill_completed": initial,
            "last_error": "previous_error",
        }
        session = FakeDatabaseSession(account=account, state=state)
        synchronizer = GmailSynchronizer(
            FakeSessionFactory(session),
            service_factory=lambda encrypted: service,
        )
        return synchronizer, service, session, state

    async def test_initial_sync_backfills_90_days_with_pagination_and_sent_mail(self):
        message_a = message_payload("message-a", labels=["SENT"])
        message_b = message_payload("message-b", labels=["UNREAD"])
        service = FakeGmailService(
            messages={"message-a": message_a, "message-b": message_b},
            list_pages={
                None: {
                    "messages": [{"id": "message-a"}, {"id": "message-a"}],
                    "nextPageToken": "next-page",
                },
                "next-page": {"messages": [{"id": "message-b"}]},
            },
            history_pages={
                ("100", None): {"historyId": "110", "history": []},
            },
        )
        synchronizer, _, _, state = self.make_sync(service)
        stored = []

        async def persist(session, message):
            stored.append(message)
            return "database-message-id", "classification-job-id"

        with patch(
            "app.gmail_sync.persist_synced_gmail_message",
            side_effect=persist,
        ):
            count = await synchronizer.sync_account(self.account_id)

        list_calls = [args for name, args in service.calls if name == "messages.list"]
        self.assertEqual(count, 2)
        self.assertEqual(len(stored), 2)
        self.assertTrue(stored[0].is_sent_by_user)
        self.assertFalse(stored[1].is_sent_by_user)
        self.assertTrue(stored[1].is_unread)
        self.assertEqual(list_calls[0]["q"], "newer_than:90d")
        self.assertEqual(list_calls[0]["maxResults"], 500)
        self.assertEqual(list_calls[1]["pageToken"], "next-page")
        self.assertTrue(state["initial_backfill_completed"])
        self.assertEqual(state["history_id"], "110")
        self.assertEqual(
            {name for name, _ in service.calls},
            {
                "users.getProfile",
                "messages.list",
                "messages.get",
                "history.list",
            },
        )

    async def test_incremental_sync_pages_history_and_deduplicates_message_events(self):
        service = FakeGmailService(
            messages={
                "message-a": message_payload("message-a", labels=["UNREAD"]),
                "message-b": message_payload("message-b", labels=["SENT"]),
            },
            history_pages={
                ("200", None): {
                    "historyId": "210",
                    "history": [
                        {
                            "messagesAdded": [
                                {"message": {"id": "message-a"}}
                            ],
                            "labelsAdded": [
                                {"message": {"id": "message-a"}}
                            ],
                        }
                    ],
                    "nextPageToken": "history-page",
                },
                ("200", "history-page"): {
                    "historyId": "220",
                    "history": [
                        {
                            "messagesAdded": [
                                {"message": {"id": "message-b"}}
                            ]
                        }
                    ],
                },
            },
        )
        synchronizer, _, _, state = self.make_sync(
            service,
            initial=True,
            history_id="200",
        )
        stored = []

        async def persist(session, message):
            stored.append(message)
            return "database-message-id", "classification-job-id"

        with patch(
            "app.gmail_sync.persist_synced_gmail_message",
            side_effect=persist,
        ):
            count = await synchronizer.sync_account(self.account_id)

        self.assertEqual(count, 2)
        self.assertEqual(len(stored), 2)
        self.assertEqual(
            [args["startHistoryId"] for name, args in service.calls if name == "history.list"],
            ["200", "200"],
        )
        self.assertFalse(any(name == "messages.list" for name, _ in service.calls))
        self.assertFalse(any(name == "users.getProfile" for name, _ in service.calls))
        self.assertEqual(state["history_id"], "220")

    async def test_expired_history_falls_back_to_safe_90_day_reconciliation(self):
        service = FakeGmailService(
            messages={"message-a": message_payload("message-a")},
            list_pages={None: {"messages": [{"id": "message-a"}]}},
            history_pages={
                ("200", None): make_http_error(404),
                ("300", None): {"historyId": "305", "history": []},
            },
            profile={"historyId": "300"},
        )
        synchronizer, _, _, state = self.make_sync(
            service,
            initial=True,
            history_id="200",
        )

        async def persist(session, message):
            return "database-message-id", "classification-job-id"

        with patch(
            "app.gmail_sync.persist_synced_gmail_message",
            side_effect=persist,
        ) as save:
            count = await synchronizer.sync_account(self.account_id)

        self.assertEqual(count, 1)
        self.assertEqual(save.await_count, 1)
        self.assertEqual(state["history_id"], "305")
        self.assertTrue(state["initial_backfill_completed"])
        self.assertEqual(
            sum(name == "messages.list" for name, _ in service.calls),
            1,
        )
        self.assertEqual(
            sum(name == "users.getProfile" for name, _ in service.calls),
            1,
        )

    async def test_api_failures_are_classified_without_returning_google_details(self):
        synchronizer, _, _, _ = self.make_sync(FakeGmailService())
        for status_code, retryable in ((503, True), (403, False)):
            with self.subTest(status_code=status_code):
                with self.assertRaises(GmailSyncError) as raised:
                    await synchronizer._execute(
                        FakeRequest(error=make_http_error(status_code))
                    )
                self.assertEqual(raised.exception.retryable, retryable)
                self.assertNotIn("synthetic response detail", str(raised.exception))

    async def test_common_gmail_http_errors_get_safe_categories_and_retry_rules(self):
        synchronizer, _, _, _ = self.make_sync(FakeGmailService())
        cases = (
            (403, "accessNotConfigured", "gmail_api_disabled", False),
            (403, "insufficientPermissions", "gmail_insufficient_permissions", False),
            (429, "userRateLimitExceeded", "gmail_api_rate_limited", True),
            (503, "backendError", "gmail_api_server_error", True),
        )

        for status_code, reason, error_code, retryable in cases:
            with self.subTest(status_code=status_code, reason=reason):
                with self.assertLogs("uvicorn.error", level="WARNING") as logs:
                    with self.assertRaises(GmailSyncError) as raised:
                        await synchronizer._execute(
                            FakeRequest(
                                error=make_http_error(status_code, reason=reason)
                            )
                        )
                self.assertEqual(raised.exception.code, error_code)
                self.assertEqual(raised.exception.retryable, retryable)
                output = "\n".join(logs.output)
                self.assertIn(f"status={status_code}", output)
                self.assertIn(f"reason={reason}", output)
                self.assertNotIn("PRIVATE GOOGLE", output)
                self.assertNotIn("PRIVATE GOOGLE", str(raised.exception))


class GmailSyncFailureTests(unittest.IsolatedAsyncioTestCase):
    async def test_status_exposes_only_known_gmail_api_error_categories(self):
        account_id = uuid4()

        class StatusSession:
            async def execute(self, statement, parameters=None):
                return FakeMappingResult([{
                    "is_active": True,
                    "credentials_stored": True,
                    "initial_backfill_completed": False,
                    "last_successful_sync_at": None,
                    "last_reconciliation_at": None,
                    "last_error": "gmail_api_disabled",
                    "job_status": "failed",
                    "job_error": None,
                }])

        result = await gmail_sync_status(StatusSession(), account_id)
        self.assertEqual(result["last_error"], "gmail_api_disabled")

    async def test_inactive_status_reports_stored_credentials_without_sync_fields(self):
        account_id = uuid4()

        class StatusSession:
            async def execute(self, statement, parameters=None):
                return FakeMappingResult([{
                    "is_active": False,
                    "credentials_stored": True,
                    "initial_backfill_completed": True,
                    "last_successful_sync_at": "secret-date",
                    "last_reconciliation_at": "secret-date",
                    "last_error": "private-error",
                    "job_status": "failed",
                    "job_error": "private-error",
                }])

        result = await gmail_sync_status(StatusSession(), account_id)
        self.assertEqual(result, {
            "status": "not_connected",
            "credentials_stored": True,
            "initial_backfill_completed": False,
            "last_successful_sync_at": None,
            "last_reconciliation_at": None,
            "last_error": None,
        })

    class Session:
        def __init__(self):
            self.calls = []
            self.commits = 0

        async def execute(self, statement, parameters=None):
            self.calls.append((str(statement), parameters or {}))
            if "SELECT id" in str(statement) and "FROM gmail_accounts" in str(statement):
                return FakeMappingResult([{"id": uuid4()}])
            return FakeMappingResult()

        async def commit(self):
            self.commits += 1

    def make_job(self, attempts=1, max_attempts=5):
        return GmailSyncJob(
            job_id=str(uuid4()),
            account_id=str(uuid4()),
            mode="manual",
            attempts=attempts,
            max_attempts=max_attempts,
            worker_id="test-worker",
        )

    def test_retry_backoff_is_bounded(self):
        self.assertEqual(retry_delay_seconds(1), 30)
        self.assertEqual(retry_delay_seconds(2), 60)
        self.assertEqual(retry_delay_seconds(10), 3600)

    async def test_retryable_failure_persists_only_safe_code_and_backoff(self):
        session = self.Session()
        job = self.make_job()
        error = GmailSyncError("gmail_api_unavailable", retryable=True)

        await fail_gmail_sync_job(session, job, error)

        job_update = session.calls[1][1]
        self.assertEqual(job_update["status"], "pending")
        self.assertEqual(job_update["error_code"], "gmail_api_unavailable")
        self.assertEqual(job_update["delay_seconds"], 30)
        self.assertEqual(session.calls[3][1]["error_code"], "gmail_api_unavailable")
        self.assertEqual(session.calls[3][1]["retryable"], True)
        self.assertEqual(session.commits, 1)

    async def test_permanent_and_exhausted_failures_stop_retrying(self):
        for job, error, expected in (
            (
                self.make_job(),
                GmailSyncError("oauth_refresh_rejected", retryable=False),
                "failed",
            ),
            (
                self.make_job(attempts=5, max_attempts=5),
                GmailSyncError("gmail_api_unavailable", retryable=True),
                "dead_letter",
            ),
        ):
            with self.subTest(expected=expected):
                session = self.Session()
                await fail_gmail_sync_job(session, job, error)
                self.assertEqual(session.calls[1][1]["status"], expected)

    async def test_worker_records_retryable_sync_error_without_logging_message_data(self):
        session = self.Session()
        job = self.make_job()

        class FailingSynchronizer:
            async def sync_account(self, account_id, *, mode):
                raise GmailSyncError("gmail_api_unavailable", retryable=True)

        worker = GmailSyncWorker(
            FakeSessionFactory(session),
            synchronizer=FailingSynchronizer(),
        )
        with self.assertLogs("uvicorn.error", level="WARNING") as logs:
            await worker._process_job(job)

        output = "\n".join(logs.output)
        self.assertIn("gmail_api_unavailable", output)
        self.assertNotIn("refresh-token", output)
        self.assertEqual(session.calls[1][1]["status"], "pending")

    async def test_categorized_retry_error_is_persisted_and_remains_retryable(self):
        session = self.Session()
        job = GmailSyncJob(
            job_id=str(uuid4()),
            account_id=str(uuid4()),
            mode="manual",
            attempts=1,
            max_attempts=5,
            worker_id="worker-1",
        )

        await fail_gmail_sync_job(
            session,
            job,
            GmailSyncError("gmail_api_rate_limited", retryable=True),
            retry_base_seconds=10,
        )

        update_calls = [parameters for _, parameters in session.calls]
        self.assertTrue(any(
            call.get("error_code") == "gmail_api_rate_limited"
            and call.get("retryable") is True
            for call in update_calls
        ))
        job_update = next(
            parameters for sql, parameters in session.calls
            if "UPDATE background_jobs" in sql
        )
        self.assertEqual(job_update["status"], "pending")

    async def test_enqueue_sync_job_uses_account_identity_and_deduplicates(self):
        class EnqueueSession(self.Session):
            async def execute(self, statement, parameters=None):
                statement_text = str(statement)
                self.calls.append((statement_text, parameters or {}))
                if "SELECT id" in statement_text and "FROM gmail_accounts" in statement_text:
                    return FakeMappingResult([{"id": uuid4()}])
                if "RETURNING id::text AS job_id" in statement_text:
                    return FakeMappingResult([{"job_id": "job-id"}])
                return FakeMappingResult()

        session = EnqueueSession()
        account_id = str(uuid4())
        job_id = await enqueue_gmail_sync_job(
            session,
            account_id,
            mode="manual",
        )

        self.assertEqual(job_id, "job-id")
        self.assertEqual(session.calls[2][1]["account_id"], account_id)
        self.assertEqual(session.calls[2][1]["mode"], "manual")
        self.assertIn("status IN ('pending', 'processing')", session.calls[2][0])

    async def test_sync_job_is_not_enqueued_for_inactive_account(self):
        class InactiveAccountSession:
            def __init__(self):
                self.calls = []

            async def execute(self, statement, parameters=None):
                self.calls.append(str(statement))
                return FakeMappingResult()

        session = InactiveAccountSession()
        job_id = await enqueue_gmail_sync_job(session, str(uuid4()))

        self.assertIsNone(job_id)
        self.assertEqual(len(session.calls), 1)
        self.assertIn("is_active = TRUE", session.calls[0])

    async def test_sync_status_sanitizes_unrecognized_database_error_text(self):
        account_id = uuid4()

        class StatusSession:
            def __init__(self):
                self.statement = None
                self.parameters = None

            async def execute(self, statement, parameters=None):
                self.statement = str(statement)
                self.parameters = parameters
                return FakeMappingResult(
                    [
                        {
                            "initial_backfill_completed": False,
                            "last_successful_sync_at": None,
                            "last_reconciliation_at": None,
                            "last_error": "private body or token detail",
                            "job_status": "failed",
                            "job_error": None,
                        }
                    ]
                )

        session = StatusSession()
        result = await gmail_sync_status(session, account_id)

        self.assertEqual(result["last_error"], "sync_failed")
        self.assertNotIn("private body or token detail", str(result))
        self.assertNotIn("account_id", result)
        self.assertIn("account.id = :account_id", session.statement)
        self.assertEqual(session.parameters["account_id"], account_id)


class GmailSyncRouteTests(unittest.TestCase):
    class RouteSession:
        def __init__(self, accounts):
            self.accounts = accounts
            self.calls = []
            self.commits = 0
            self.rollbacks = 0

        async def execute(self, statement, parameters=None):
            self.calls.append((str(statement), parameters or {}))
            if "SELECT is_active, encrypted_refresh_token" in str(statement):
                return FakeMappingResult(
                    [{"is_active": True, "encrypted_refresh_token": "encrypted"}]
                )
            return FakeMappingResult(self.accounts)

        async def commit(self):
            self.commits += 1

        async def rollback(self):
            self.rollbacks += 1

    def make_client(self, session):
        async def fake_get_session():
            yield session

        return TestClient(main.app), fake_get_session

    def authenticated_client(self, account_id):
        client = TestClient(main.app)
        client.cookies.set(
            main.APP_SESSION_COOKIE_NAME,
            main.create_app_session(account_id),
        )
        return client

    def test_sync_endpoint_queues_without_exposing_credentials_or_content(self):
        account_id = str(uuid4())
        session = self.RouteSession([{"account_id": account_id}])
        client = self.authenticated_client(account_id)

        async def fake_get_session():
            yield session

        with patch.object(main, "get_session", fake_get_session), patch.object(
            main,
            "enqueue_gmail_sync_job",
            new=AsyncMock(return_value="sync-job-id"),
        ) as enqueue:
            response = client.post(
                "/sync/google",
                headers={"origin": main.settings.frontend_origin},
            )

        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json(), {"status": "queued"})
        enqueue.assert_awaited_once_with(session, account_id)
        self.assertIn("WHERE id = :account_id", session.calls[0][0])
        self.assertEqual(session.calls[0][1]["account_id"], UUID(account_id))
        self.assertNotIn("refresh-token", response.text)

    def test_sync_endpoint_requires_authenticated_session(self):
        response = TestClient(main.app).post(
            "/sync/google",
            headers={"origin": main.settings.frontend_origin},
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            response.json(),
            {"detail": {"status": "application_session_required"}},
        )

    def test_sync_endpoint_rejects_cross_origin_request(self):
        account_id = uuid4()
        client = self.authenticated_client(account_id)

        response = client.post(
            "/sync/google",
            headers={"origin": "https://attacker.example"},
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            response.json(),
            {"detail": {"status": "same_origin_request_required"}},
        )

    def test_cors_allows_configured_frontend_with_credentials(self):
        response = TestClient(main.app).options(
            "/sync/google",
            headers={
                "Origin": main.settings.frontend_origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "accept",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.headers["access-control-allow-origin"],
            main.settings.frontend_origin,
        )
        self.assertEqual(response.headers["access-control-allow-credentials"], "true")

    def test_sync_endpoint_reports_disconnected_account(self):
        session = self.RouteSession([])
        account_id = uuid4()
        client = self.authenticated_client(account_id)

        async def fake_get_session():
            yield session

        with patch.object(main, "get_session", fake_get_session):
            response = client.post(
                "/sync/google",
                headers={"origin": main.settings.frontend_origin},
            )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json(),
            {"detail": {"status": "gmail_not_connected"}},
        )

    def test_status_endpoint_returns_sanitized_sync_status(self):
        session = self.RouteSession([])
        account_id = uuid4()
        client = self.authenticated_client(account_id)

        async def fake_get_session():
            yield session

        expected = {
            "status": "idle",
            "credentials_stored": True,
            "initial_backfill_completed": False,
            "last_successful_sync_at": None,
            "last_reconciliation_at": None,
            "last_error": None,
        }
        with patch.object(main, "get_session", fake_get_session), patch.object(
            main,
            "gmail_sync_status",
            new=AsyncMock(return_value=expected),
        ) as sync_status:
            response = client.get("/sync/google/status")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), expected)
        sync_status.assert_awaited_once_with(session, account_id)

    def test_status_endpoint_requires_authenticated_session(self):
        response = TestClient(main.app).get("/sync/google/status")

        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            response.json(),
            {"detail": {"status": "application_session_required"}},
        )


if __name__ == "__main__":
    unittest.main()
