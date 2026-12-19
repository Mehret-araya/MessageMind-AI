import copy
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

TEST_ENV = {
    "POSTGRES_DB": "test_database",
    "POSTGRES_USER": "test_user",
    "POSTGRES_PASSWORD": "test_password",
    "POSTGRES_HOST": "localhost",
    "POSTGRES_PORT": "5432",
    "OAUTH_TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode("ascii"),
}

with patch.dict(os.environ, TEST_ENV, clear=False):
    from app import main
    from app.classification import DeadLetter
    from app.classification_jobs import (
        ClassificationJob,
        record_classification_failure,
    )
    from app.gmail_sync import GmailSyncError
    from app.gmail_sync_worker import GmailSyncJob, fail_gmail_sync_job
    from app.local_data import (
        LocalGmailAccountNotFound,
        delete_local_gmail_data,
    )
    from app.classification_jobs import enqueue_classification_job
    from app.session_auth import (
        APP_SESSION_COOKIE_NAME,
        APP_SESSION_TTL_SECONDS,
        create_app_session,
        validate_app_session,
    )


CONFIRMATION = "DELETE MY LOCAL GMAIL DATA"
FRONTEND_ORIGIN = "http://127.0.0.1:5173"
DELETE_ACTION = "delete-local-gmail-data"


class FakeResult:
    def __init__(self, rows=()):
        self.rows = list(rows)

    def mappings(self):
        return self

    def first(self):
        return self.rows[0] if self.rows else None

    def all(self):
        return self.rows


def make_seeded_state(*, extended_analysis=True):
    account_id, other_account_id = uuid4(), uuid4()
    message_id, other_message_id = uuid4(), uuid4()
    sync_job_id, class_job_id = uuid4(), uuid4()
    other_sync_job_id, other_class_job_id = uuid4(), uuid4()
    analysis_columns = {
        "deadline_evidence_message_id",
        "deadline_evidence_text",
    }
    if extended_analysis:
        analysis_columns.update(
            {
                "response_evidence_message_id",
                "response_evidence_text",
                "action_evidence_message_id",
                "action_evidence_text",
                "priority_evidence_message_id",
                "priority_evidence_text",
            }
        )
    target_analysis = {
        "message_id": message_id,
        "deadline_evidence_message_id": other_message_id,
        "deadline_evidence_text": "other message evidence",
    }
    other_analysis = {
        "message_id": other_message_id,
        "deadline_evidence_message_id": message_id,
        "deadline_evidence_text": "deleted message evidence",
    }
    if extended_analysis:
        for field in ("response", "action", "priority"):
            target_analysis[f"{field}_evidence_message_id"] = other_message_id
            target_analysis[f"{field}_evidence_text"] = "other message evidence"
            other_analysis[f"{field}_evidence_message_id"] = message_id
            other_analysis[f"{field}_evidence_text"] = "deleted message evidence"
    return account_id, other_account_id, message_id, {
        "accounts": [
            {
                "id": account_id,
                "email_address": "primary@example.test",
                "encrypted_refresh_token": "encrypted-refresh-token",
                "is_active": True,
                "last_synced_at": "previous-sync",
            },
            {
                "id": other_account_id,
                "email_address": "unrelated@example.test",
                "encrypted_refresh_token": "other-encrypted-token",
                "is_active": True,
                "last_synced_at": "other-sync",
            },
        ],
        "messages": [
            {"id": message_id, "account_id": account_id, "body_text": "private"},
            {
                "id": other_message_id,
                "account_id": other_account_id,
                "body_text": "unrelated",
            },
        ],
        "threads": [
            {"account_id": account_id, "gmail_thread_id": "target-thread"},
            {"account_id": other_account_id, "gmail_thread_id": "other-thread"},
        ],
        "analysis": [target_analysis, other_analysis],
        "analysis_columns": analysis_columns,
        "action_states": [
            {"message_id": message_id},
            {"message_id": other_message_id},
        ],
        "corrections": [
            {"message_id": message_id},
            {"message_id": other_message_id},
        ],
        "sync_state": [
            {"account_id": account_id},
            {"account_id": other_account_id},
        ],
        "jobs": [
            {
                "id": sync_job_id,
                "job_type": "gmail_sync",
                "payload": {"account_id": str(account_id)},
            },
            {
                "id": class_job_id,
                "job_type": "classification",
                "payload": {"message_id": str(message_id)},
            },
            {
                "id": other_sync_job_id,
                "job_type": "gmail_sync",
                "payload": {"account_id": str(other_account_id)},
            },
            {
                "id": other_class_job_id,
                "job_type": "classification",
                "payload": {"message_id": str(other_message_id)},
            },
        ],
        "processing_errors": [
            {"message_id": message_id, "job_id": class_job_id},
            {"message_id": None, "job_id": sync_job_id},
            {"message_id": other_message_id, "job_id": other_class_job_id},
        ],
        "ai_usage_events": [
            {"message_id": message_id},
            {"message_id": other_message_id},
        ],
        "vip_senders": [
            {"account_id": account_id, "sender_email": "vip@example.test"},
            {"account_id": other_account_id, "sender_email": "other@example.test"},
        ],
        "oauth_authorization_states": [{"state_hash": "unrelated-state"}],
    }, {
        "sync_job_id": sync_job_id,
        "class_job_id": class_job_id,
    }


class FakeRelationalSession:
    def __init__(self, state, *, fail_on=None):
        self.state = copy.deepcopy(state)
        self.original_state = copy.deepcopy(state)
        self.fail_on = fail_on
        self.calls = []
        self.commits = 0
        self.rollbacks = 0

    async def execute(self, statement, parameters=None):
        sql = str(statement).strip()
        parameters = parameters or {}
        self.calls.append((sql, parameters))
        if self.fail_on and self.fail_on in sql:
            raise SQLAlchemyError("synthetic database failure")

        if sql.startswith("SELECT id") and "FROM gmail_accounts" in sql:
            account_id = parameters["account_id"]
            return FakeResult(
                row
                for row in self.state["accounts"]
                if row["id"] == account_id
                and (
                    "is_active = TRUE" not in sql
                    or row["is_active"]
                )
            )
        if sql.startswith("SELECT is_active, encrypted_refresh_token"):
            account_id = parameters["account_id"]
            return FakeResult(
                {
                    "is_active": row["is_active"],
                    "encrypted_refresh_token": row["encrypted_refresh_token"],
                }
                for row in self.state["accounts"]
                if row["id"] == account_id
            )
        if "JOIN gmail_messages AS message" in sql:
            message_id = parameters["message_id"]
            return FakeResult(
                {"id": account["id"]}
                for account in self.state["accounts"]
                if any(
                    message["id"] == message_id
                    and message["account_id"] == account["id"]
                    for message in self.state["messages"]
                )
            )
        if sql.startswith("SELECT column_name"):
            return FakeResult(
                {"column_name": column_name}
                for column_name in self.state["analysis_columns"]
            )
        if sql.startswith("UPDATE gmail_accounts"):
            if "encrypted_refresh_token" in parameters:
                for account in self.state["accounts"]:
                    if (
                        account["id"] == parameters["id"]
                        and account["encrypted_refresh_token"]
                        == parameters["encrypted_refresh_token"]
                    ):
                        account["encrypted_refresh_token"] = ""
                        account["is_active"] = False
                        return FakeResult([{"id": account["id"]}])
            for account in self.state["accounts"]:
                if account["id"] == parameters["account_id"]:
                    account["is_active"] = False
                    account["last_synced_at"] = None
            return FakeResult()
        if sql.startswith("SELECT id") and "FROM gmail_messages" in sql:
            return FakeResult(
                {"id": message["id"]}
                for message in self.state["messages"]
                if message["account_id"] == parameters["account_id"]
            )
        if sql.startswith("SELECT id") and "FROM background_jobs" in sql:
            message_ids = set(parameters.get("message_id_text", ()))
            account_id = parameters["account_id_text"]
            return FakeResult(
                {"id": job["id"]}
                for job in self.state["jobs"]
                if (
                    job["job_type"] == "gmail_sync"
                    and job["payload"].get("account_id") == account_id
                )
                or (
                    job["job_type"] == "classification"
                    and job["payload"].get("message_id") in message_ids
                )
            )
        if sql.startswith("DELETE FROM processing_errors"):
            message_ids = set(parameters.get("message_ids", ()))
            job_ids = set(parameters.get("job_ids", ()))
            self.state["processing_errors"] = [
                row
                for row in self.state["processing_errors"]
                if row["message_id"] not in message_ids
                and row["job_id"] not in job_ids
            ]
            return FakeResult()
        if sql.startswith("DELETE FROM ai_usage_events"):
            message_ids = set(parameters["message_ids"])
            self.state["ai_usage_events"] = [
                row
                for row in self.state["ai_usage_events"]
                if row["message_id"] not in message_ids
            ]
            return FakeResult()
        if sql.startswith("DELETE FROM background_jobs"):
            job_ids = set(parameters["job_ids"])
            self.state["jobs"] = [
                row for row in self.state["jobs"] if row["id"] not in job_ids
            ]
            return FakeResult()
        if sql.startswith("DELETE FROM gmail_messages"):
            account_id = parameters["account_id"]
            removed_ids = {
                message["id"]
                for message in self.state["messages"]
                if message["account_id"] == account_id
            }
            self.state["messages"] = [
                message
                for message in self.state["messages"]
                if message["account_id"] != account_id
            ]
            for table in ("analysis", "action_states", "corrections"):
                self.state[table] = [
                    row
                    for row in self.state[table]
                    if row["message_id"] not in removed_ids
                ]
            return FakeResult()
        if sql.startswith("UPDATE message_analysis"):
            message_ids = set(parameters["message_ids"])
            pairs = (
                ("deadline_evidence_message_id", "deadline_evidence_text"),
                ("response_evidence_message_id", "response_evidence_text"),
                ("action_evidence_message_id", "action_evidence_text"),
                ("priority_evidence_message_id", "priority_evidence_text"),
            )
            for row in self.state["analysis"]:
                for message_column, text_column in pairs:
                    if (
                        message_column in self.state["analysis_columns"]
                        and row.get(message_column) in message_ids
                    ):
                        row[message_column] = None
                        row[text_column] = None
            return FakeResult()
        if "AS credentials_stored" in sql and "FROM gmail_accounts AS account" in sql:
            account = next(
                (
                    row for row in self.state["accounts"]
                    if row["id"] == parameters["account_id"]
                ),
                None,
            )
            if account is None:
                return FakeResult()
            return FakeResult([{
                "account_id": str(account["id"]),
                "is_active": account["is_active"],
                "credentials_stored": bool(account["encrypted_refresh_token"]),
                "initial_backfill_completed": False,
                "last_successful_sync_at": None,
                "last_reconciliation_at": None,
                "last_error": None,
                "job_status": None,
                "job_error": None,
            }])
        if sql.startswith("DELETE FROM gmail_threads"):
            self.state["threads"] = [
                row
                for row in self.state["threads"]
                if row["account_id"] != parameters["account_id"]
            ]
            return FakeResult()
        if sql.startswith("DELETE FROM gmail_sync_state"):
            self.state["sync_state"] = [
                row
                for row in self.state["sync_state"]
                if row["account_id"] != parameters["account_id"]
            ]
            return FakeResult()
        if sql.startswith("DELETE FROM vip_senders"):
            self.state["vip_senders"] = [
                row
                for row in self.state["vip_senders"]
                if row["account_id"] != parameters["account_id"]
            ]
            return FakeResult()
        raise AssertionError(f"Unexpected SQL in deletion test: {sql}")

    async def commit(self):
        self.commits += 1
        self.original_state = copy.deepcopy(self.state)

    async def rollback(self):
        self.rollbacks += 1
        self.state = copy.deepcopy(self.original_state)


class AppSessionTests(unittest.TestCase):
    def test_signed_session_is_account_bound_and_short_lived(self):
        account_id = uuid4()
        token = create_app_session(account_id, now=1000)

        self.assertEqual(validate_app_session(token, now=1001), account_id)
        self.assertIsNone(
            validate_app_session(token, now=1000 + APP_SESSION_TTL_SECONDS)
        )
        self.assertIsNone(validate_app_session(token + "tampered", now=1001))
        self.assertIsNone(validate_app_session("malformed", now=1001))

    def test_signed_session_survives_restart_and_page_refresh_until_expiry(self):
        account_id = uuid4()
        token = create_app_session(account_id, now=1000)

        # Session validation has no process-local state, so a new backend worker
        # using the same configured signing key can validate this cookie.
        self.assertEqual(validate_app_session(token, now=1001), account_id)
        self.assertEqual(
            validate_app_session(token, now=1000 + 12 * 60 * 60),
            account_id,
        )
        self.assertIsNone(
            validate_app_session(token, now=1000 + APP_SESSION_TTL_SECONDS)
        )


class LocalGmailDataDeletionTests(unittest.IsolatedAsyncioTestCase):
    async def test_deletes_account_data_and_preserves_unrelated_data_and_credentials(self):
        account_id, other_account_id, message_id, state, identifiers = (
            make_seeded_state()
        )
        session = FakeRelationalSession(state)

        await delete_local_gmail_data(session, account_id)

        accounts = {row["id"]: row for row in session.state["accounts"]}
        self.assertEqual(len(accounts), 2)
        self.assertFalse(accounts[account_id]["is_active"])
        self.assertIsNone(accounts[account_id]["last_synced_at"])
        self.assertEqual(
            accounts[account_id]["encrypted_refresh_token"],
            "encrypted-refresh-token",
        )
        self.assertEqual(
            accounts[other_account_id],
            next(row for row in state["accounts"] if row["id"] == other_account_id),
        )
        self.assertEqual(
            [row["id"] for row in session.state["messages"]],
            [
                next(
                    row["id"]
                    for row in state["messages"]
                    if row["account_id"] == other_account_id
                )
            ],
        )
        for table in (
            "threads",
            "sync_state",
            "vip_senders",
        ):
            self.assertTrue(
                all(row["account_id"] == other_account_id for row in session.state[table]),
                table,
            )
        for table in ("analysis", "action_states", "corrections"):
            self.assertEqual(len(session.state[table]), 1, table)
            self.assertEqual(
                session.state[table][0]["message_id"],
                next(
                    row["id"]
                    for row in state["messages"]
                    if row["account_id"] == other_account_id
                ),
                table,
            )
        remaining_analysis = session.state["analysis"][0]
        for field in (
            "deadline",
            "response",
            "action",
            "priority",
        ):
            message_column = f"{field}_evidence_message_id"
            text_column = f"{field}_evidence_text"
            if message_column in state["analysis_columns"]:
                self.assertIsNone(remaining_analysis[message_column])
                self.assertIsNone(remaining_analysis[text_column])
        self.assertEqual(len(session.state["jobs"]), 2)
        self.assertEqual(
            len(session.state["processing_errors"]),
            1,
        )
        self.assertEqual(len(session.state["ai_usage_events"]), 1)
        self.assertEqual(
            session.state["oauth_authorization_states"],
            state["oauth_authorization_states"],
        )
        self.assertNotIn(message_id, [row["id"] for row in session.state["messages"]])
        self.assertNotIn(
            identifiers["sync_job_id"],
            [row["id"] for row in session.state["jobs"]],
        )
        self.assertNotIn(
            identifiers["class_job_id"],
            [row["id"] for row in session.state["jobs"]],
        )
        self.assertEqual(session.commits, 1)
        self.assertEqual(session.rollbacks, 0)
        self.assertFalse(
            any(sql.startswith("DELETE FROM gmail_accounts") for sql, _ in session.calls)
        )

    async def test_deletion_supports_schema_before_extended_classification_migration(self):
        account_id, _, _, state, _ = make_seeded_state(extended_analysis=False)
        session = FakeRelationalSession(state)

        await delete_local_gmail_data(session, account_id)

        evidence_update = next(
            sql
            for sql, _ in session.calls
            if sql.startswith("UPDATE message_analysis")
        )
        self.assertIn("deadline_evidence_message_id", evidence_update)
        self.assertNotIn("response_evidence_message_id", evidence_update)
        self.assertEqual(session.commits, 1)

    async def test_repeated_deletion_is_idempotent(self):
        account_id, _, _, state, _ = make_seeded_state()
        session = FakeRelationalSession(state)

        await delete_local_gmail_data(session, account_id)
        await delete_local_gmail_data(session, account_id)

        self.assertEqual(session.commits, 2)
        self.assertEqual(len(session.state["accounts"]), 2)
        self.assertEqual(len(session.state["messages"]), 1)

    async def test_database_failure_rolls_back_all_changes(self):
        account_id, _, _, state, _ = make_seeded_state()
        session = FakeRelationalSession(state, fail_on="DELETE FROM gmail_threads")

        with self.assertRaises(SQLAlchemyError):
            await delete_local_gmail_data(session, account_id)

        self.assertEqual(session.state, state)
        self.assertEqual(session.commits, 0)
        self.assertEqual(session.rollbacks, 1)

    async def test_missing_account_rolls_back_without_deleting_other_accounts(self):
        _, _, _, state, _ = make_seeded_state()
        session = FakeRelationalSession(state)

        with self.assertRaises(LocalGmailAccountNotFound):
            await delete_local_gmail_data(session, uuid4())

        self.assertEqual(session.state, state)
        self.assertEqual(session.rollbacks, 1)

    async def test_inflight_worker_failures_cannot_recreate_deleted_data(self):
        account_id, _, message_id, state, identifiers = make_seeded_state()
        session = FakeRelationalSession(state)
        await delete_local_gmail_data(session, account_id)

        await fail_gmail_sync_job(
            session,
            GmailSyncJob(
                job_id=str(identifiers["sync_job_id"]),
                account_id=str(account_id),
                mode="manual",
                attempts=1,
                max_attempts=5,
                worker_id="sync-worker",
            ),
            GmailSyncError("gmail_api_unavailable", retryable=True),
        )
        retryable = await record_classification_failure(
            session,
            ClassificationJob(
                job_id=str(identifiers["class_job_id"]),
                payload={"message_id": str(message_id)},
                attempts=1,
                max_attempts=5,
                worker_id="classification-worker",
            ),
            DeadLetter(
                message_id=str(message_id),
                attempts=1,
                error_type="classification_failed",
            ),
        )

        self.assertFalse(retryable)
        self.assertTrue(
            all(
                row["account_id"] != account_id
                for row in session.state["messages"]
            )
        )
        self.assertEqual(len(session.state["processing_errors"]), 1)
        self.assertEqual(len(session.state["jobs"]), 2)

    async def test_deleted_message_cannot_be_requeued_for_classification(self):
        account_id, _, message_id, state, _ = make_seeded_state()
        session = FakeRelationalSession(state)
        await delete_local_gmail_data(session, account_id)
        job_count = len(session.state["jobs"])

        job_id = await enqueue_classification_job(session, str(message_id))

        self.assertIsNone(job_id)
        self.assertEqual(len(session.state["jobs"]), job_count)
        self.assertTrue(
            all(
                row["account_id"] != account_id
                for row in session.state["messages"]
            )
        )


class LocalGmailDataDeletionRouteTests(unittest.TestCase):
    def make_request(self, *, session_cookie=True):
        account_id, other_account_id, _, state, _ = make_seeded_state()
        database_session = FakeRelationalSession(state)
        client = TestClient(main.app, base_url="http://127.0.0.1:8000")
        if session_cookie:
            client.cookies.set(
                APP_SESSION_COOKIE_NAME,
                create_app_session(account_id),
            )

        async def fake_get_session():
            yield database_session

        patcher = patch.object(main, "get_session", fake_get_session)
        patcher.start()
        self.addCleanup(patcher.stop)
        return client, database_session, account_id, other_account_id

    def post_delete(self, client, *, confirmation=CONFIRMATION, headers=None):
        request_headers = {
            "Origin": FRONTEND_ORIGIN,
            "X-MessageMind-Action": DELETE_ACTION,
        }
        request_headers.update(headers or {})
        return client.post(
            "/privacy/gmail-data/delete",
            json={"confirmation": confirmation},
            headers=request_headers,
        )

    def test_requires_signed_session(self):
        client, _, _, _ = self.make_request(session_cookie=False)
        response = self.post_delete(client)
        revoke_response = client.post(
            "/oauth/google/revoke",
            headers={"Origin": FRONTEND_ORIGIN},
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            response.json(),
            {"detail": {"status": "application_session_required"}},
        )
        self.assertEqual(revoke_response.status_code, 401)

    def test_requires_exact_origin_and_explicit_confirmation(self):
        client, session, _, _ = self.make_request()

        wrong_origin = self.post_delete(
            client,
            headers={"Origin": "http://attacker.example"},
        )
        wrong_action = self.post_delete(
            client,
            headers={"X-MessageMind-Action": "other-action"},
        )
        wrong_confirmation = self.post_delete(
            client,
            confirmation="DELETE",
        )

        self.assertEqual(wrong_origin.status_code, 403)
        self.assertEqual(wrong_action.status_code, 403)
        self.assertEqual(wrong_confirmation.status_code, 422)
        self.assertEqual(session.commits, 0)

    def test_authorized_confirmed_request_deletes_data_without_exposing_content(self):
        client, session, account_id, other_account_id = self.make_request()
        response = self.post_delete(client)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "deleted"})
        self.assertNotIn("private", response.text)
        self.assertNotIn("encrypted-refresh-token", response.text)
        account_rows = {row["id"]: row for row in session.state["accounts"]}
        self.assertFalse(account_rows[account_id]["is_active"])
        self.assertTrue(account_rows[other_account_id]["is_active"])
        self.assertEqual(session.commits, 1)

    def test_database_failure_returns_sanitized_error_and_rolls_back(self):
        client, session, _, _ = self.make_request()
        session.fail_on = "DELETE FROM gmail_threads"
        original_state = copy.deepcopy(session.original_state)

        response = self.post_delete(client)

        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json(),
            {"detail": {"status": "database_unavailable"}},
        )
        self.assertEqual(session.state, original_state)
        self.assertGreaterEqual(session.rollbacks, 1)

    def test_fully_revoked_account_rejects_signed_session(self):
        client, session, account_id, _ = self.make_request()
        account = next(row for row in session.state["accounts"] if row["id"] == account_id)
        account["is_active"] = False
        account["encrypted_refresh_token"] = ""

        response = client.get("/sync/google/status")

        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            response.json(),
            {"detail": {"status": "application_session_required"}},
        )

    def test_inactive_account_with_stored_token_can_access_safe_sync_status(self):
        client, session, account_id, _ = self.make_request()
        account = next(row for row in session.state["accounts"] if row["id"] == account_id)
        account["is_active"] = False
        session.original_state = copy.deepcopy(session.state)

        response = client.get("/sync/google/status")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "status": "not_connected",
            "credentials_stored": True,
            "initial_backfill_completed": False,
            "last_successful_sync_at": None,
            "last_reconciliation_at": None,
            "last_error": None,
        })
        self.assertNotIn("encrypted-refresh-token", response.text)
        self.assertEqual(session.state["accounts"][0]["id"], account_id)

    def test_session_status_remains_available_across_page_refresh_requests(self):
        client, _, _, _ = self.make_request()

        first = client.get("/sync/google/status")
        refreshed = client.get("/sync/google/status")

        self.assertEqual(first.status_code, 200)
        self.assertEqual(refreshed.status_code, 200)

    def test_delete_failed_revoke_then_safe_status_and_revoke_retry(self):
        client, session, account_id, _ = self.make_request()
        deleted = self.post_delete(client)

        with patch.object(main, "revoke_credentials", side_effect=main.OAuthStateError("Google unavailable")) as revoke:
            failed = client.post(
                "/oauth/google/revoke",
                headers={"Origin": FRONTEND_ORIGIN},
            )
        self.assertEqual(failed.status_code, 502)
        revoke.assert_called_once_with("encrypted-refresh-token")

        status_response = client.get("/sync/google/status")
        self.assertEqual(status_response.status_code, 200)
        self.assertEqual(status_response.json()["status"], "not_connected")
        self.assertTrue(status_response.json()["credentials_stored"])
        self.assertNotIn("encrypted-refresh-token", status_response.text)

        with patch.object(main, "revoke_credentials") as retry:
            retried = client.post(
                "/oauth/google/revoke",
                headers={"Origin": FRONTEND_ORIGIN},
            )
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(retried.status_code, 200)
        retry.assert_called_once_with("encrypted-refresh-token")
        account = next(row for row in session.state["accounts"] if row["id"] == account_id)
        self.assertEqual(account["encrypted_refresh_token"], "")

    def test_local_deletion_then_revocation_uses_same_browser_session(self):
        client, session, account_id, _ = self.make_request()
        deleted = self.post_delete(client)
        with patch.object(main, "revoke_credentials") as revoke:
            revoked = client.post(
                "/oauth/google/revoke",
                headers={"Origin": FRONTEND_ORIGIN},
            )

        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(revoked.status_code, 200)
        revoke.assert_called_once_with("encrypted-refresh-token")
        account = next(row for row in session.state["accounts"] if row["id"] == account_id)
        self.assertEqual(account["encrypted_refresh_token"], "")


if __name__ == "__main__":
    unittest.main()
