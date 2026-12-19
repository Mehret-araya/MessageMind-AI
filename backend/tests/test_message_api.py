import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

TEST_ENV = {
    "POSTGRES_DB": "test_database",
    "POSTGRES_USER": "test_user",
    "POSTGRES_PASSWORD": "test_password",
    "POSTGRES_HOST": "127.0.0.1",
    "POSTGRES_PORT": "1",
    "OAUTH_TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode("ascii"),
}

with patch.dict(os.environ, TEST_ENV, clear=False):
    from app import main
    from app.session_auth import APP_SESSION_COOKIE_NAME, create_app_session


class FakeResult:
    def __init__(self, rows):
        self.rows = list(rows)

    def mappings(self):
        return self

    def first(self):
        return self.rows[0] if self.rows else None

    def one(self):
        if len(self.rows) != 1:
            raise AssertionError("expected exactly one synthetic row")
        return self.rows[0]

    def all(self):
        return self.rows


class MessageAPIEndpointTests(unittest.TestCase):
    class Session:
        def __init__(self, account_id):
            self.account_id = account_id
            self.calls = []

        async def execute(self, statement, parameters=None):
            sql = str(statement).strip()
            parameters = parameters or {}
            self.calls.append((sql, parameters))
            if sql.startswith("SELECT is_active, encrypted_refresh_token"):
                return FakeResult([{
                    "is_active": True,
                    "encrypted_refresh_token": "encrypted-test-value",
                }])
            if "COUNT(DISTINCT message.thread_id)" in sql:
                return FakeResult([{
                    "total_messages": 3,
                    "unique_threads": 2,
                    "classified_messages": 2,
                    "unclassified_messages": 1,
                    "urgent_messages": 1,
                    "needs_reply": 1,
                    "upcoming_deadlines": 1,
                    "unread_messages": 2,
                }])
            if sql.startswith("SELECT COUNT(*) AS total"):
                return FakeResult([{"total": 3}])
            if "analysis.classification_source AS classification_source" in sql:
                return FakeResult([{
                    "id": "synthetic-message-id",
                    "sender": "sender@example.test",
                    "subject": "Synthetic subject",
                    "received_at": "2026-01-02T03:04:05+00:00",
                    "is_unread": True,
                    "classification_source": "rules",
                    "classification_confidence": 0.9,
                    "response_requirement": "Required",
                    "deadline_type": "Explicit",
                    "deadline_at": "2026-01-03T03:04:05+00:00",
                    "urgency": "URGENT",
                    "reply_status": "Open",
                }])
            raise AssertionError(f"unexpected synthetic SQL: {sql}")

        async def rollback(self):
            return None


    def make_client(self, account_id=None, *, authenticated=True):
        account_id = account_id or uuid4()
        session = self.Session(account_id)

        async def fake_get_session():
            yield session

        client = TestClient(main.app)
        if authenticated:
            client.cookies.set(
                APP_SESSION_COOKIE_NAME,
                create_app_session(account_id),
            )
        return client, session, account_id, patch.object(
            main,
            "get_session",
            fake_get_session,
        )

    def test_dashboard_stats_requires_authenticated_session(self):
        client, session, _, session_patch = self.make_client(authenticated=False)
        with session_patch:
            response = client.get("/dashboard/stats")

        self.assertEqual(response.status_code, 401)
        self.assertEqual(session.calls, [])

    def test_dashboard_stats_returns_database_aggregates_for_session_account(self):
        client, session, account_id, session_patch = self.make_client()
        with session_patch:
            response = client.get("/dashboard/stats")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "total_messages": 3,
            "unique_threads": 2,
            "classified_messages": 2,
            "unclassified_messages": 1,
            "urgent_messages": 1,
            "needs_reply": 1,
            "upcoming_deadlines": 1,
            "unread_messages": 2,
        })
        stats_call = next(call for call in session.calls if "COUNT(DISTINCT" in call[0])
        self.assertIn("message.account_id = :account_id", stats_call[0])
        self.assertEqual(stats_call[1]["account_id"], account_id)

    def test_inbox_requires_authenticated_session(self):
        client, session, _, session_patch = self.make_client(authenticated=False)
        with session_patch:
            response = client.get("/messages")

        self.assertEqual(response.status_code, 401)
        self.assertEqual(session.calls, [])

    def test_inbox_paginates_filters_and_returns_only_safe_metadata(self):
        client, session, account_id, session_patch = self.make_client()
        with session_patch:
            response = client.get(
                "/messages",
                params={
                    "priority": "URGENT",
                    "response_requirement": "Required",
                    "reply_status": "Open",
                    "unread": "true",
                    "q": "sender",
                    "limit": 1,
                    "offset": 1,
                },
            )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["total"], 3)
        self.assertEqual(payload["limit"], 1)
        self.assertEqual(payload["offset"], 1)
        self.assertTrue(payload["has_more"])
        self.assertEqual(payload["items"][0]["sender"], "sender@example.test")
        self.assertEqual(payload["items"][0]["urgency"], "URGENT")
        self.assertEqual(payload["items"][0]["reply_status"], "Open")
        self.assertNotIn("body_text", payload["items"][0])
        self.assertNotIn("evidence", payload["items"][0])

        count_call = next(call for call in session.calls if call[0].startswith("SELECT COUNT(*)"))
        page_call = next(call for call in session.calls if "classification_source AS classification_source" in call[0])
        for sql, parameters in (count_call, page_call):
            self.assertIn("message.account_id = :account_id", sql)
            # asyncpg/PostgreSQL cannot infer the types of optional NULL binds
            # used in IS NULL expressions unless the query casts them.
            self.assertIn("CAST(:priority AS TEXT) IS NULL", sql)
            self.assertIn("CAST(:response_requirement AS TEXT) IS NULL", sql)
            self.assertIn("CAST(:reply_status AS TEXT) IS NULL", sql)
            self.assertIn("CAST(:unread AS BOOLEAN) IS NULL", sql)
            self.assertIn("CAST(:search AS TEXT) IS NULL", sql)
            self.assertEqual(parameters["account_id"], account_id)
            self.assertEqual(parameters["priority"], "URGENT")
            self.assertEqual(parameters["response_requirement"], "Required")
            self.assertEqual(parameters["reply_status"], "Open")
            self.assertTrue(parameters["unread"])
            self.assertEqual(parameters["search"], "%sender%")
        self.assertEqual(page_call[1]["limit"], 1)
        self.assertEqual(page_call[1]["offset"], 1)
        self.assertIn("LIMIT :limit OFFSET :offset", page_call[0])
        self.assertNotIn("body_text", page_call[0])
        self.assertNotIn("evidence_text", page_call[0])

    def test_inbox_rejects_invalid_filters_and_page_size(self):
        client, _, _, session_patch = self.make_client()
        with session_patch:
            bad_priority = client.get("/messages", params={"priority": "CRITICAL"})
            bad_limit = client.get("/messages", params={"limit": 101})

        self.assertEqual(bad_priority.status_code, 422)
        self.assertEqual(bad_limit.status_code, 422)


if __name__ == "__main__":
    unittest.main()
