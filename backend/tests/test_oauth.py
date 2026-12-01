import os
import unittest
from unittest.mock import AsyncMock, Mock, patch

from cryptography.fernet import Fernet
from fastapi import HTTPException
from fastapi.testclient import TestClient
from google.auth.exceptions import RefreshError
from pydantic import SecretStr, ValidationError
from requests import RequestException

TEST_DATABASE_ENV = {
    "POSTGRES_DB": "test_database",
    "POSTGRES_USER": "test_user",
    "POSTGRES_PASSWORD": "test_password",
    "POSTGRES_HOST": "localhost",
    "POSTGRES_PORT": "5432",
    "GOOGLE_OAUTH_CLIENT_ID": "test-client.apps.googleusercontent.com",
    "GOOGLE_OAUTH_CLIENT_SECRET": "test-client-secret",
    "OAUTH_TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode("ascii"),
}


def load_modules():
    with patch.dict(os.environ, TEST_DATABASE_ENV, clear=False):
        from app import oauth
        from app import main
        from app.config import Settings

    return oauth, main, Settings


oauth, main, Settings = load_modules()
oauth.settings.google_oauth_client_id = TEST_DATABASE_ENV["GOOGLE_OAUTH_CLIENT_ID"]
oauth.settings.google_oauth_client_secret = SecretStr(
    TEST_DATABASE_ENV["GOOGLE_OAUTH_CLIENT_SECRET"]
)
oauth.settings.oauth_token_encryption_key = SecretStr(
    TEST_DATABASE_ENV["OAUTH_TOKEN_ENCRYPTION_KEY"]
)


class OAuthEncryptionTests(unittest.TestCase):
    def test_refresh_token_round_trip(self):
        encrypted = oauth.encrypt_refresh_token("refresh-token-value")
        self.assertNotIn("refresh-token-value", encrypted)
        self.assertEqual(
            oauth.decrypt_refresh_token(encrypted),
            "refresh-token-value",
        )

    def test_rejects_empty_refresh_token(self):
        with self.assertRaises(ValueError):
            oauth.encrypt_refresh_token("")

    def test_rejects_tampered_ciphertext(self):
        encrypted = oauth.encrypt_refresh_token("refresh-token-value")
        tampered = encrypted[:-1] + ("A" if encrypted[-1] != "A" else "B")
        with self.assertRaises(oauth.OAuthStateError):
            oauth.decrypt_refresh_token(tampered)


class OAuthStateTests(unittest.TestCase):
    def test_state_creation_is_secure_and_hash_only_is_stored(self):
        first, first_hash = oauth.create_authorization_state()
        second, second_hash = oauth.create_authorization_state()
        self.assertNotEqual(first, second)
        self.assertNotEqual(first, first_hash)
        self.assertEqual(
            oauth.hashlib.sha256(first.encode("ascii")).hexdigest(),
            first_hash,
        )

    def test_browser_binding_creation_is_unique_and_hashed(self):
        first, first_hash = oauth.create_browser_binding()
        second, second_hash = oauth.create_browser_binding()
        self.assertNotEqual(first, second)
        self.assertNotEqual(first, first_hash)
        self.assertEqual(
            oauth.hashlib.sha256(first.encode("ascii")).hexdigest(),
            first_hash,
        )

    def test_malformed_and_missing_state_are_rejected(self):
        for state in (None, "", "abc", "contains spaces", "../state"):
            with self.assertRaises(oauth.OAuthStateError):
                oauth.validate_authorization_state(state)

    def test_malformed_and_missing_browser_binding_are_rejected(self):
        for binding in (None, "", "short", "contains spaces"):
            with self.assertRaises(oauth.OAuthStateError):
                oauth.validate_browser_binding(binding)

    def test_authorization_code_malformed_values_are_rejected(self):
        for code in (None, "", "code with spaces", "code\nvalue"):
            with self.assertRaises(oauth.OAuthStateError):
                oauth.validate_authorization_code(code)

    def test_authorization_url_uses_only_gmail_readonly_scope(self):
        url = oauth.authorization_url("test-state")
        self.assertIn("gmail.readonly", url)
        self.assertNotIn("gmail.modify", url)
        self.assertNotIn("gmail.compose", url)


class ScopeValidationTests(unittest.TestCase):
    def test_exact_gmail_readonly_scope_is_accepted(self):
        self.assertTrue(
            oauth.validate_granted_scopes([oauth.GMAIL_READONLY_SCOPE])
        )

    def test_missing_scope_information_is_rejected(self):
        self.assertFalse(oauth.validate_granted_scopes(None))
        self.assertFalse(oauth.validate_granted_scopes(""))

    def test_additional_scope_is_rejected(self):
        self.assertFalse(
            oauth.validate_granted_scopes(
                [oauth.GMAIL_READONLY_SCOPE, "https://www.googleapis.com/auth/userinfo.email"]
            )
        )

    def test_different_scope_is_rejected(self):
        self.assertFalse(
            oauth.validate_granted_scopes(
                ["https://www.googleapis.com/auth/gmail.modify"]
            )
        )


class OAuthConfigurationTests(unittest.TestCase):
    def test_redirect_uri_accepts_loopback_http(self):
        settings = Settings(
            POSTGRES_DB="test",
            POSTGRES_USER="test",
            POSTGRES_PASSWORD="test",
            GOOGLE_OAUTH_REDIRECT_URI="http://127.0.0.1:8000/oauth/google/callback",
        )
        self.assertEqual(
            settings.google_oauth_redirect_uri,
            "http://127.0.0.1:8000/oauth/google/callback",
        )

    def test_redirect_uri_rejects_remote_http(self):
        with self.assertRaises(ValidationError):
            Settings(
                POSTGRES_DB="test",
                POSTGRES_USER="test",
                POSTGRES_PASSWORD="test",
                GOOGLE_OAUTH_REDIRECT_URI="http://example.com/oauth/google/callback",
            )

    def test_redirect_uri_rejects_query_fragment_and_credentials(self):
        for value in (
            "https://example.com/callback?tenant=test",
            "https://example.com/callback#fragment",
            "https://user@example.com/callback",
        ):
            with self.assertRaises(ValidationError):
                Settings(
                    POSTGRES_DB="test",
                    POSTGRES_USER="test",
                    POSTGRES_PASSWORD="test",
                    GOOGLE_OAUTH_REDIRECT_URI=value,
                )

    def test_invalid_fernet_key_is_rejected(self):
        with self.assertRaises(ValidationError):
            Settings(
                POSTGRES_DB="test",
                POSTGRES_USER="test",
                POSTGRES_PASSWORD="test",
                OAUTH_TOKEN_ENCRYPTION_KEY="not-a-fernet-key",
            )

    def test_missing_oauth_configuration_has_safe_start_response(self):
        client = TestClient(main.app)
        with patch.object(oauth.settings, "google_oauth_client_id", None):
            response = client.post("/oauth/google/start")
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("secret", response.text.lower())


class OAuthRouteTests(unittest.TestCase):
    def test_authorization_denial_with_missing_binding_is_safe(self):
        client = TestClient(main.app)
        state = oauth.create_authorization_state()[0]
        response = client.get(
            "/oauth/google/callback",
            params={"state": state, "error": "access_denied"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("access_denied", response.text)

    def test_malformed_callback_state_is_safe(self):
        client = TestClient(main.app)
        response = client.get(
            "/oauth/google/callback",
            params={"state": "malformed", "code": "authorization-code"},
        )
        self.assertEqual(response.status_code, 400)


class OAuthTransactionTests(unittest.IsolatedAsyncioTestCase):
    class MappingResult:
        def __init__(self, rows):
            self.rows = rows

        def mappings(self):
            return self

        def first(self):
            return self.rows[0] if self.rows else None

    class FakeSession:
        def __init__(self, rows):
            self.rows = rows
            self.commits = 0
            self.rollbacks = 0

        async def execute(self, statement, parameters=None):
            return OAuthTransactionTests.MappingResult(self.rows)

        async def commit(self):
            self.commits += 1

        async def rollback(self):
            self.rollbacks += 1

    async def test_state_expiry_and_reuse_are_rejected(self):
        session = self.FakeSession([])
        with self.assertRaises(HTTPException) as raised:
            await main.consume_oauth_state(
                session,
                "a" * 64,
                "b" * 64,
            )
        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(session.commits, 1)

    async def test_browser_binding_mismatch_is_rejected(self):
        session = self.FakeSession([])
        with self.assertRaises(HTTPException):
            await main.consume_oauth_state(
                session,
                "a" * 64,
                "wrong-binding" * 5,
            )

    async def test_database_failure_is_sanitized(self):
        session = self.FakeSession([])

        async def fail(*args, **kwargs):
            raise main.SQLAlchemyError("sensitive database detail")

        session.execute = fail
        with self.assertRaises(main.SQLAlchemyError):
            await main.consume_oauth_state(session, "a" * 64, "b" * 64)

    async def test_revocation_uses_network_outside_database_transaction(self):
        select_session = Mock()
        select_session.commit = AsyncMock()
        select_session.rollback = AsyncMock()

        class AccountRows:
            def all(self):
                return [{
                    "id": "account-id",
                    "encrypted_refresh_token": "encrypted-token",
                }]

        class SelectResult:
            def mappings(self):
                return AccountRows()

        select_session.execute = AsyncMock(
            return_value=SelectResult()
        )

        update_session = Mock()
        update_session.commit = AsyncMock()
        update_session.rollback = AsyncMock()

        class UpdateRows:
            def first(self):
                return {"id": "account-id"}

        class UpdateResult:
            def mappings(self):
                return UpdateRows()

        update_session.execute = AsyncMock(
            return_value=UpdateResult()
        )

        sessions = iter((select_session, update_session))

        async def fake_get_session():
            yield next(sessions)

        with patch.object(main, "get_session", fake_get_session), patch.object(
            main,
            "revoke_credentials",
        ) as revoke:
            response = await main.revoke_google_oauth()

        revoke.assert_called_once_with("encrypted-token")
        self.assertEqual(response, {"status": "disconnected"})
        select_session.commit.assert_awaited_once()
        update_session.commit.assert_awaited_once()


class PrimaryAccountTests(unittest.TestCase):
    def test_different_primary_account_is_rejected(self):
        with self.assertRaises(HTTPException) as raised:
            main.ensure_primary_account(
                [{"email_address": "existing@gmail.com"}],
                "different@gmail.com",
            )
        self.assertEqual(raised.exception.status_code, 409)

    def test_same_primary_account_is_allowed(self):
        main.ensure_primary_account(
            [{"email_address": "existing@gmail.com"}],
            "existing@gmail.com",
        )

    def test_multiple_active_accounts_are_rejected(self):
        with self.assertRaises(HTTPException) as raised:
            main.ensure_primary_account(
                [
                    {"email_address": "one@gmail.com"},
                    {"email_address": "two@gmail.com"},
                ],
                "one@gmail.com",
            )
        self.assertEqual(raised.exception.status_code, 409)


class TokenLifecycleTests(unittest.TestCase):
    def test_refresh_failure_is_safe(self):
        from google.oauth2.credentials import Credentials

        with patch.object(
            Credentials,
            "refresh",
            side_effect=RefreshError("expired"),
        ):
            with patch("app.oauth.Request"):
                with self.assertRaises(oauth.OAuthStateError):
                    oauth.refresh_credentials(
                        oauth.encrypt_refresh_token("refresh-token")
                    )

    def test_revocation_network_failure_is_safe(self):
        encrypted = oauth.encrypt_refresh_token("refresh-token")
        with patch("app.oauth.requests.post", side_effect=RequestException("network")):
            with self.assertRaises(oauth.OAuthStateError):
                oauth.revoke_credentials(encrypted)

    def test_revocation_http_failure_is_safe(self):
        encrypted = oauth.encrypt_refresh_token("refresh-token")
        response = Mock(ok=False)
        with patch("app.oauth.requests.post", return_value=response):
            with self.assertRaises(oauth.OAuthStateError):
                oauth.revoke_credentials(encrypted)


class OAuthMigrationTests(unittest.TestCase):
    def test_migration_002_remains_unchanged(self):
        import pathlib

        path = (
            pathlib.Path(__file__).parents[2]
            / "database"
            / "migrations"
            / "002_oauth_state.sql"
        )
        sql = path.read_text(encoding="utf-8")
        self.assertIn("state_hash TEXT NOT NULL UNIQUE", sql)
        self.assertIn("expires_at TIMESTAMPTZ NOT NULL", sql)
        self.assertIn("consumed_at TIMESTAMPTZ", sql)

    def test_migration_003_adds_binding_and_active_account_guard(self):
        import pathlib

        path = (
            pathlib.Path(__file__).parents[2]
            / "database"
            / "migrations"
            / "003_oauth_browser_binding_and_account_guard.sql"
        )
        sql = path.read_text(encoding="utf-8")
        self.assertIn("browser_binding_hash TEXT", sql)
        self.assertIn("uq_gmail_accounts_single_active", sql)

    def test_migration_004_enforces_browser_binding(self):
        import pathlib

        path = (
            pathlib.Path(__file__).parents[2]
            / "database"
            / "migrations"
            / "004_oauth_binding_not_null.sql"
        )
        sql = path.read_text(encoding="utf-8")
        self.assertIn("ALTER COLUMN browser_binding_hash SET NOT NULL", sql)
        self.assertIn("^[0-9a-f]{64}$", sql)


if __name__ == "__main__":
    unittest.main()
