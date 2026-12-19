import io
import logging
import os
import time
import unittest
from http.cookies import SimpleCookie
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

from cryptography.fernet import Fernet
from fastapi import HTTPException
from fastapi.testclient import TestClient
from google.auth.exceptions import RefreshError
from pydantic import SecretStr, ValidationError
from requests import RequestException, Timeout
from starlette.requests import Request as StarletteRequest
from starlette.responses import Response as StarletteResponse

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
        from app.access_logging import (
            QueryStringRedactingFilter,
            install_uvicorn_access_log_filter,
        )
        from app import oauth
        from app import main
        from app.config import Settings

    return (
        oauth,
        main,
        Settings,
        QueryStringRedactingFilter,
        install_uvicorn_access_log_filter,
    )


(
    oauth,
    main,
    Settings,
    QueryStringRedactingFilter,
    install_uvicorn_access_log_filter,
) = load_modules()
oauth.settings.google_oauth_client_id = TEST_DATABASE_ENV["GOOGLE_OAUTH_CLIENT_ID"]
oauth.settings.google_oauth_client_secret = SecretStr(
    TEST_DATABASE_ENV["GOOGLE_OAUTH_CLIENT_SECRET"]
)
oauth.settings.oauth_token_encryption_key = SecretStr(
    TEST_DATABASE_ENV["OAUTH_TOKEN_ENCRYPTION_KEY"]
)


def authenticated_request(account_id):
    session_token = main.create_app_session(account_id)
    return StarletteRequest(
        {
            "type": "http",
            "headers": [
                (
                    b"origin",
                    main.settings.frontend_origin.encode("ascii"),
                ),
                (
                    b"cookie",
                    f"{main.APP_SESSION_COOKIE_NAME}={session_token}".encode("ascii"),
                )
            ],
        }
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
        state, _ = oauth.create_authorization_state()
        binding, _ = oauth.create_browser_binding()
        verifier = oauth.derive_pkce_code_verifier(state, binding)
        url = oauth.authorization_url(state, verifier)
        query = parse_qs(urlsplit(url).query)
        self.assertIn("gmail.readonly", url)
        self.assertNotIn("gmail.modify", url)
        self.assertNotIn("gmail.compose", url)
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertEqual(
            query["code_challenge"],
            [
                oauth.base64.urlsafe_b64encode(
                    oauth.hashlib.sha256(verifier.encode("ascii")).digest()
                )
                .rstrip(b"=")
                .decode("ascii")
            ],
        )

    def test_pkce_verifier_is_reproducible_and_bound_to_browser_cookie(self):
        state, _ = oauth.create_authorization_state()
        binding, _ = oauth.create_browser_binding()
        other_binding, _ = oauth.create_browser_binding()

        verifier = oauth.derive_pkce_code_verifier(state, binding)

        self.assertRegex(verifier, oauth.PKCE_VERIFIER_PATTERN)
        self.assertEqual(
            verifier,
            oauth.derive_pkce_code_verifier(state, binding),
        )
        self.assertNotEqual(
            verifier,
            oauth.derive_pkce_code_verifier(state, other_binding),
        )

    def test_code_exchange_sends_matching_pkce_verifier_to_google(self):
        state, _ = oauth.create_authorization_state()
        binding, _ = oauth.create_browser_binding()
        verifier = oauth.derive_pkce_code_verifier(state, binding)
        real_factory = oauth.Flow.from_client_config
        token_request = {}

        def fake_flow_factory(*args, **kwargs):
            flow = real_factory(*args, **kwargs)

            def fake_fetch_token(token_uri, **request_parameters):
                token_request.update(request_parameters)
                flow.oauth2session.token = {
                    "access_token": "test-access-token",
                    "refresh_token": "test-refresh-token",
                    "scope": oauth.GMAIL_READONLY_SCOPE,
                    "expires_at": time.time() + 3600,
                }
                return flow.oauth2session.token

            flow.oauth2session.fetch_token = fake_fetch_token
            return flow

        with patch.object(
            oauth.Flow,
            "from_client_config",
            side_effect=fake_flow_factory,
        ) as flow_factory:
            credentials = oauth.exchange_authorization_code(
                "authorization-code",
                verifier,
            )

        self.assertEqual(flow_factory.call_args.kwargs["code_verifier"], verifier)
        self.assertFalse(
            flow_factory.call_args.kwargs["autogenerate_code_verifier"]
        )
        self.assertEqual(token_request["code_verifier"], verifier)
        self.assertTrue(
            oauth.validate_granted_scopes(credentials.granted_scopes)
        )
        self.assertEqual(credentials.refresh_token, "test-refresh-token")

    def test_code_exchange_raises_specific_error_when_refresh_token_is_missing(self):
        credentials = Mock(
            granted_scopes=[oauth.GMAIL_READONLY_SCOPE],
            refresh_token=None,
        )
        flow = Mock(credentials=credentials)

        with patch.object(oauth.Flow, "from_client_config", return_value=flow):
            with self.assertRaises(oauth.OAuthRefreshTokenMissingError):
                oauth.exchange_authorization_code(
                    "authorization-code",
                    "A" * 43,
                )

        flow.fetch_token.assert_called_once_with(code="authorization-code")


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
        client = TestClient(
            main.app,
            base_url="http://127.0.0.1:8000",
        )
        with patch.multiple(
            oauth.settings,
            google_oauth_client_id=None,
            google_oauth_client_secret=None,
            oauth_token_encryption_key=None,
        ):
            response = client.get("/oauth/google/start")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json(),
            {
                "detail": {
                    "status": "oauth_not_configured",
                    "missing_settings": [
                        "GOOGLE_OAUTH_CLIENT_ID",
                        "GOOGLE_OAUTH_CLIENT_SECRET",
                        "OAUTH_TOKEN_ENCRYPTION_KEY",
                    ],
                }
            },
        )
        self.assertNotIn(TEST_DATABASE_ENV["GOOGLE_OAUTH_CLIENT_SECRET"], response.text)
        self.assertNotIn(TEST_DATABASE_ENV["OAUTH_TOKEN_ENCRYPTION_KEY"], response.text)

    def test_blank_oauth_configuration_is_reported_as_missing(self):
        with patch.multiple(
            oauth.settings,
            google_oauth_client_id=" ",
            google_oauth_client_secret=SecretStr(" "),
            oauth_token_encryption_key=SecretStr(" "),
        ):
            self.assertEqual(
                oauth.missing_oauth_settings(),
                (
                    "GOOGLE_OAUTH_CLIENT_ID",
                    "GOOGLE_OAUTH_CLIENT_SECRET",
                    "OAUTH_TOKEN_ENCRYPTION_KEY",
                ),
            )
            with self.assertRaises(oauth.OAuthConfigurationError):
                oauth._require_oauth_configuration()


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


class OAuthBrowserFlowTests(unittest.TestCase):
    class Result:
        def __init__(self, row=None):
            self.row = row

        def mappings(self):
            return self

        def first(self):
            return self.row

    class Session:
        def __init__(self, row=None):
            self.result = OAuthBrowserFlowTests.Result(row)
            self.execute_calls = []
            self.commits = 0
            self.rollbacks = 0

        async def execute(self, statement, parameters=None):
            self.execute_calls.append((str(statement), parameters))
            return self.result

        async def commit(self):
            self.commits += 1

        async def rollback(self):
            self.rollbacks += 1

    callback_uri = "http://127.0.0.1:8000/oauth/google/callback"

    def test_browser_start_sets_short_lived_host_only_binding_and_redirects(self):
        client = TestClient(
            main.app,
            base_url="http://127.0.0.1:8000",
            follow_redirects=False,
        )
        session = self.Session()

        async def fake_get_session():
            yield session

        with patch.object(
            main.settings,
            "google_oauth_redirect_uri",
            self.callback_uri,
        ), patch.object(main.settings, "oauth_cookie_secure", False), patch.object(
            main,
            "get_session",
            fake_get_session,
        ):
            response = client.get("/oauth/google/start")

        self.assertEqual(response.status_code, 302)
        location = response.headers["location"]
        self.assertEqual(urlsplit(location).hostname, "accounts.google.com")
        query = parse_qs(urlsplit(location).query)
        state = query["state"][0]
        self.assertEqual(query["scope"], [oauth.GMAIL_READONLY_SCOPE])

        binding = client.cookies.get(oauth.OAUTH_COOKIE_NAME)
        self.assertIsNotNone(binding)
        stored_parameters = session.execute_calls[0][1]
        self.assertEqual(
            stored_parameters["state_hash"],
            oauth.hashlib.sha256(state.encode("ascii")).hexdigest(),
        )
        self.assertEqual(
            stored_parameters["binding_hash"],
            oauth.hashlib.sha256(binding.encode("ascii")).hexdigest(),
        )

        cookie = SimpleCookie()
        cookie.load(response.headers["set-cookie"])
        binding_cookie = cookie[oauth.OAUTH_COOKIE_NAME]
        self.assertTrue(binding_cookie["httponly"])
        self.assertEqual(binding_cookie["samesite"], "lax")
        self.assertEqual(binding_cookie["max-age"], str(oauth.OAUTH_STATE_TTL_SECONDS))
        self.assertEqual(binding_cookie["path"], "/")
        self.assertEqual(binding_cookie["domain"], "")
        self.assertEqual(binding_cookie["secure"], "")
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_browser_start_returns_sanitized_error_when_database_connection_is_refused(self):
        client = TestClient(
            main.app,
            base_url="http://127.0.0.1:8000",
            follow_redirects=False,
        )
        session = self.Session()

        async def fail_execute(*args, **kwargs):
            raise ConnectionRefusedError("sensitive-connection-detail")

        session.execute = fail_execute

        async def fake_get_session():
            yield session

        with patch.object(
            main.settings,
            "google_oauth_redirect_uri",
            self.callback_uri,
        ), patch.object(
            main,
            "get_session",
            fake_get_session,
        ):
            response = client.get("/oauth/google/start")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json(),
            {"detail": {"status": "database_unavailable"}},
        )
        self.assertNotIn("sensitive-connection-detail", response.text)
        self.assertEqual(session.rollbacks, 1)

    def test_callback_accepts_binding_from_same_browser_start(self):
        client = TestClient(
            main.app,
            base_url="http://127.0.0.1:8000",
            follow_redirects=False,
        )
        start_session = self.Session()
        callback_session = self.Session({"id": "consumed-state"})
        sessions = iter((start_session, callback_session))

        async def fake_get_session():
            yield next(sessions)

        with patch.object(
            main.settings,
            "google_oauth_redirect_uri",
            self.callback_uri,
        ), patch.object(main.settings, "oauth_cookie_secure", False), patch.object(
            main,
            "get_session",
            fake_get_session,
        ):
            start_response = client.get("/oauth/google/start")
            state = parse_qs(
                urlsplit(start_response.headers["location"]).query
            )["state"][0]
            callback_response = client.get(
                "/oauth/google/callback",
                params={"state": state, "error": "access_denied"},
            )

        self.assertEqual(callback_response.status_code, 400)
        self.assertEqual(
            callback_response.json(),
            {"detail": {"status": "authorization_denied"}},
        )
        binding = client.cookies.get(oauth.OAUTH_COOKIE_NAME)
        callback_parameters = callback_session.execute_calls[0][1]
        self.assertEqual(
            callback_parameters["binding_hash"],
            oauth.hashlib.sha256(binding.encode("ascii")).hexdigest(),
        )
        self.assertEqual(callback_session.commits, 1)

    def test_callback_reuses_browser_derived_pkce_verifier(self):
        client = TestClient(
            main.app,
            base_url="http://127.0.0.1:8000",
            follow_redirects=False,
        )
        start_session = self.Session()
        callback_session = self.Session({"id": "consumed-state"})
        sessions = iter((start_session, callback_session))

        async def fake_get_session():
            yield next(sessions)

        with patch.object(
            main.settings,
            "google_oauth_redirect_uri",
            self.callback_uri,
        ), patch.object(main.settings, "oauth_cookie_secure", False), patch.object(
            main,
            "get_session",
            fake_get_session,
        ), patch.object(
            main,
            "exchange_authorization_code",
            side_effect=oauth.OAuthStateError("sensitive exchange detail"),
        ) as exchange:
            with self.assertLogs("uvicorn.error", level="WARNING") as log_output:
                start_response = client.get("/oauth/google/start")
                start_url = start_response.headers["location"]
                state = parse_qs(urlsplit(start_url).query)["state"][0]
                binding = client.cookies.get(oauth.OAUTH_COOKIE_NAME)
                expected_verifier = oauth.derive_pkce_code_verifier(
                    state,
                    binding,
                )
                callback_response = client.get(
                    "/oauth/google/callback",
                    params={
                        "state": state,
                        "code": "authorization-code-sensitive",
                    },
                )

        self.assertEqual(
            exchange.call_args.args,
            ("authorization-code-sensitive", expected_verifier),
        )
        challenge = oauth.base64.urlsafe_b64encode(
            oauth.hashlib.sha256(expected_verifier.encode("ascii")).digest()
        ).rstrip(b"=").decode("ascii")
        self.assertEqual(
            parse_qs(urlsplit(start_url).query)["code_challenge"],
            [challenge],
        )
        self.assertEqual(callback_response.status_code, 400)
        self.assertEqual(
            callback_response.json(),
            {"detail": {"status": "oauth_exchange_failed"}},
        )
        self.assertIn("stage=authorization_code_exchange", log_output.output[0])
        self.assertNotIn("sensitive exchange detail", log_output.output[0])

    def test_callback_persists_only_encrypted_refresh_token(self):
        client = TestClient(
            main.app,
            base_url="http://127.0.0.1:8000",
            follow_redirects=False,
        )
        start_session = self.Session()
        consume_session = self.Session({"id": "consumed-state"})
        account_id = str(uuid4())
        refresh_token = "refresh-token-never-store-plaintext"
        access_token = "access-token-never-log"
        client_secret = TEST_DATABASE_ENV["GOOGLE_OAUTH_CLIENT_SECRET"]
        encryption_key = TEST_DATABASE_ENV["OAUTH_TOKEN_ENCRYPTION_KEY"]
        captured_parameters = []

        class Result:
            def __init__(self, rows=None, row=None):
                self.rows = rows or []
                self.row = row

            def mappings(self):
                return self

            def all(self):
                return self.rows

            def first(self):
                return self.row

        class PersistenceSession:
            async def execute(inner_self, statement, parameters=None):
                sql = str(statement)
                captured_parameters.append((sql, parameters))
                if "SELECT id, email_address" in sql:
                    return Result(rows=[])
                if "INSERT INTO gmail_accounts" in sql:
                    return Result(row={"id": account_id})
                return Result()

            async def commit(inner_self):
                return None

            async def rollback(inner_self):
                return None

        sessions = iter((start_session, consume_session, PersistenceSession()))

        async def fake_get_session():
            yield next(sessions)

        credentials = Mock(
            token=access_token,
            refresh_token=refresh_token,
        )
        log_records = []

        class CaptureHandler(logging.Handler):
            def emit(self, record):
                log_records.append(self.format(record))

        error_logger = logging.getLogger("uvicorn.error")
        access_logger = logging.getLogger("uvicorn.access")
        handler = CaptureHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        error_logger.addHandler(handler)
        access_logger.addHandler(handler)
        try:
            with patch.object(
                main.settings,
                "google_oauth_redirect_uri",
                self.callback_uri,
            ), patch.object(
                main.settings,
                "oauth_cookie_secure",
                False,
            ), patch.object(
                main,
                "get_session",
                fake_get_session,
            ), patch.object(
                main,
                "exchange_authorization_code",
                return_value=credentials,
            ), patch.object(
                main,
                "gmail_primary_address",
                return_value="primary@gmail.com",
            ):
                start_response = client.get("/oauth/google/start")
                state = parse_qs(
                    urlsplit(start_response.headers["location"]).query
                )["state"][0]
                response = client.get(
                    "/oauth/google/callback",
                    params={"state": state, "code": "authorization-code"},
                )
        finally:
            error_logger.removeHandler(handler)
            access_logger.removeHandler(handler)

        self.assertEqual(response.status_code, 200)
        response_text = response.text
        self.assertNotIn(refresh_token, response_text)
        self.assertNotIn(access_token, response_text)
        self.assertNotIn(client_secret, response_text)
        self.assertNotIn(encryption_key, response_text)
        self.assertEqual(response.json()["status"], "connected")
        self.assertEqual(
            main.validate_app_session(
                client.cookies.get(main.APP_SESSION_COOKIE_NAME)
            ),
            UUID(account_id),
        )
        cookies = SimpleCookie()
        for set_cookie in response.headers.get_list("set-cookie"):
            cookies.load(set_cookie)
        session_cookie = cookies[main.APP_SESSION_COOKIE_NAME]
        self.assertTrue(session_cookie["httponly"])
        self.assertEqual(session_cookie["samesite"], "strict")
        self.assertEqual(session_cookie["path"], "/")
        self.assertEqual(session_cookie["domain"], "")
        self.assertFalse(session_cookie["secure"])
        self.assertEqual(
            session_cookie["max-age"],
            str(main.APP_SESSION_TTL_SECONDS),
        )

        account_insert = next(
            (sql, params)
            for sql, params in captured_parameters
            if "INSERT INTO gmail_accounts" in sql
        )
        self.assertIn("encrypted_refresh_token", account_insert[0])
        encrypted_refresh_token = account_insert[1]["refresh_token"]
        self.assertNotEqual(encrypted_refresh_token, refresh_token)
        self.assertEqual(
            Fernet(encryption_key.encode("ascii"))
            .decrypt(encrypted_refresh_token.encode("ascii"))
            .decode("utf-8"),
            refresh_token,
        )
        self.assertEqual(
            oauth.decrypt_refresh_token(encrypted_refresh_token),
            refresh_token,
        )
        with patch.object(
            oauth.settings,
            "oauth_token_encryption_key",
            SecretStr(Fernet.generate_key().decode("ascii")),
        ):
            with self.assertRaises(oauth.OAuthStateError):
                oauth.decrypt_refresh_token(encrypted_refresh_token)

        all_parameters = repr(captured_parameters)
        all_logs = "\n".join(log_records)
        for secret in (refresh_token, access_token, client_secret, encryption_key):
            self.assertNotIn(secret, all_parameters)
            self.assertNotIn(secret, all_logs)

    def _run_callback_persistence(
        self,
        *,
        existing_active_accounts,
        account_id,
        sync_states,
        email_address="primary@gmail.com",
    ):
        client = TestClient(
            main.app,
            base_url="http://127.0.0.1:8000",
            follow_redirects=False,
        )
        start_session = self.Session()
        consume_session = self.Session({"id": "consumed-state"})
        captured_statements = []

        class Result:
            def __init__(self, rows=None, row=None):
                self.rows = rows or []
                self.row = row

            def mappings(self):
                return self

            def all(self):
                return self.rows

            def first(self):
                return self.row

        class ReconnectSession:
            async def execute(inner_self, statement, parameters=None):
                sql = str(statement)
                captured_statements.append((sql, parameters))
                if "SELECT id, email_address" in sql:
                    return Result(rows=existing_active_accounts)
                if "INSERT INTO gmail_accounts" in sql:
                    return Result(row={"id": account_id})
                if "INSERT INTO gmail_sync_state" in sql:
                    normalized_sql = " ".join(sql.split())
                    target_id = parameters["account_id"]
                    if target_id not in sync_states:
                        sync_states[target_id] = {
                            "account_id": target_id,
                            "history_id": None,
                            "initial_backfill_completed": False,
                            "last_successful_sync_at": None,
                            "last_reconciliation_at": None,
                            "last_error": None,
                        }
                    elif "DO UPDATE" in normalized_sql:
                        sync_states[target_id]["initial_backfill_completed"] = False
                    return Result()
                return Result()

            async def commit(inner_self):
                return None

            async def rollback(inner_self):
                return None

        sessions = iter((start_session, consume_session, ReconnectSession()))

        async def fake_get_session():
            yield next(sessions)

        credentials = Mock(
            token="access-token-value",
            refresh_token="refresh-token-value",
        )
        with patch.object(
            main.settings,
            "google_oauth_redirect_uri",
            self.callback_uri,
        ), patch.object(
            main.settings,
            "oauth_cookie_secure",
            False,
        ), patch.object(
            main,
            "get_session",
            fake_get_session,
        ), patch.object(
            main,
            "exchange_authorization_code",
            return_value=credentials,
        ), patch.object(
            main,
            "gmail_primary_address",
            return_value=email_address,
        ):
            start_response = client.get("/oauth/google/start")
            state = parse_qs(
                urlsplit(start_response.headers["location"]).query
            )["state"][0]
            response = client.get(
                "/oauth/google/callback",
                params={"state": state, "code": "authorization-code"},
            )

        return response, captured_statements

    def test_callback_uses_do_nothing_and_preserves_sync_state_on_reconnect(self):
        account_id = str(uuid4())
        preserved_state = {
            "account_id": account_id,
            "history_id": "987654",
            "initial_backfill_completed": True,
            "last_successful_sync_at": "2026-12-03T12:00:00+00:00",
            "last_reconciliation_at": "2026-12-03T06:00:00+00:00",
            "last_error": "oauth_refresh_rejected",
        }
        scenarios = (
            (
                "connected_account_reconnect",
                [{"id": account_id, "email_address": "primary@gmail.com"}],
            ),
            (
                "disconnected_account_reconnect_with_retained_state",
                [],
            ),
        )

        for label, existing_active_accounts in scenarios:
            with self.subTest(scenario=label):
                sync_states = {account_id: dict(preserved_state)}
                response, statements = self._run_callback_persistence(
                    existing_active_accounts=existing_active_accounts,
                    account_id=account_id,
                    sync_states=sync_states,
                )

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["status"], "connected")
                sync_state_sql, sync_state_params = next(
                    (sql, params)
                    for sql, params in statements
                    if "INSERT INTO gmail_sync_state" in sql
                )
                normalized_sql = " ".join(sync_state_sql.split())
                self.assertIn("ON CONFLICT (account_id) DO NOTHING", normalized_sql)
                self.assertNotIn("DO UPDATE", normalized_sql)
                self.assertEqual(sync_state_params, {"account_id": account_id})
                self.assertEqual(sync_states[account_id], preserved_state)

    def test_callback_initializes_sync_state_when_no_prior_row_exists(self):
        for label, existing_active_accounts in (
            ("first_connection", []),
            ("reconnect_after_local_data_deletion", []),
        ):
            with self.subTest(scenario=label):
                account_id = str(uuid4())
                sync_states = {}
                response, _ = self._run_callback_persistence(
                    existing_active_accounts=existing_active_accounts,
                    account_id=account_id,
                    sync_states=sync_states,
                )

                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    sync_states[account_id],
                    {
                        "account_id": account_id,
                        "history_id": None,
                        "initial_backfill_completed": False,
                        "last_successful_sync_at": None,
                        "last_reconciliation_at": None,
                        "last_error": None,
                    },
                )

    def test_callback_rejects_different_account_without_touching_sync_state(self):
        account_id = str(uuid4())
        preserved_state = {
            "account_id": account_id,
            "history_id": "112233",
            "initial_backfill_completed": True,
            "last_successful_sync_at": "2026-12-03T12:00:00+00:00",
            "last_reconciliation_at": "2026-12-03T06:00:00+00:00",
            "last_error": None,
        }
        sync_states = {account_id: dict(preserved_state)}

        response, statements = self._run_callback_persistence(
            existing_active_accounts=[
                {"id": account_id, "email_address": "primary@gmail.com"}
            ],
            account_id=account_id,
            sync_states=sync_states,
            email_address="other@gmail.com",
        )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json(),
            {"detail": {"status": "different_primary_gmail_account"}},
        )
        self.assertFalse(
            any("INSERT INTO gmail_sync_state" in sql for sql, _ in statements)
        )
        self.assertEqual(sync_states[account_id], preserved_state)

    def test_callback_rejects_missing_binding(self):
        client = TestClient(main.app, base_url="http://127.0.0.1:8000")
        state = oauth.create_authorization_state()[0]

        response = client.get(
            "/oauth/google/callback",
            params={"state": state, "error": "access_denied"},
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json(),
            {"detail": {"status": "invalid_or_missing_oauth_binding"}},
        )

    def test_callback_rejects_invalid_state_even_with_binding_cookie(self):
        client = TestClient(main.app, base_url="http://127.0.0.1:8000")
        binding, _ = oauth.create_browser_binding()
        client.cookies.set(oauth.OAUTH_COOKIE_NAME, binding)

        response = client.get(
            "/oauth/google/callback",
            params={"state": "invalid", "error": "access_denied"},
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json(),
            {"detail": {"status": "invalid_or_missing_oauth_binding"}},
        )

    def test_callback_rejects_expired_state_even_when_binding_cookie_remains(self):
        client = TestClient(
            main.app,
            base_url="http://127.0.0.1:8000",
            follow_redirects=False,
        )
        start_session = self.Session()
        expired_session = self.Session()
        sessions = iter((start_session, expired_session))

        async def fake_get_session():
            yield next(sessions)

        with patch.object(
            main.settings,
            "google_oauth_redirect_uri",
            self.callback_uri,
        ), patch.object(main.settings, "oauth_cookie_secure", False), patch.object(
            main,
            "get_session",
            fake_get_session,
        ):
            start_response = client.get("/oauth/google/start")
            state = parse_qs(
                urlsplit(start_response.headers["location"]).query
            )["state"][0]
            callback_response = client.get(
                "/oauth/google/callback",
                params={"state": state, "error": "access_denied"},
            )

        self.assertEqual(callback_response.status_code, 400)
        self.assertEqual(
            callback_response.json(),
            {"detail": {"status": "invalid_expired_reused_or_mismatched_state"}},
        )
        self.assertIn("expires_at > NOW()", expired_session.execute_calls[0][0])

    def test_start_rejects_host_mismatch_to_prevent_cookie_scope_mismatch(self):
        client = TestClient(
            main.app,
            base_url="http://localhost:8000",
            follow_redirects=False,
        )
        with patch.object(
            main.settings,
            "google_oauth_redirect_uri",
            self.callback_uri,
        ):
            response = client.get("/oauth/google/start")

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json(),
            {"detail": {"status": "oauth_start_origin_mismatch"}},
        )

    def test_https_start_marks_binding_cookie_secure(self):
        callback_uri = "https://127.0.0.1:8000/oauth/google/callback"
        client = TestClient(
            main.app,
            base_url="https://127.0.0.1:8000",
            follow_redirects=False,
        )
        session = self.Session()

        async def fake_get_session():
            yield session

        with patch.object(
            main.settings,
            "google_oauth_redirect_uri",
            callback_uri,
        ), patch.object(main.settings, "oauth_cookie_secure", False), patch.object(
            main,
            "get_session",
            fake_get_session,
        ):
            response = client.get("/oauth/google/start")

        cookie = SimpleCookie()
        cookie.load(response.headers["set-cookie"])
        self.assertTrue(cookie[oauth.OAUTH_COOKIE_NAME]["secure"])


class OAuthCallbackDiagnosticTests(unittest.TestCase):
    callback_uri = "http://127.0.0.1:8000/oauth/google/callback"

    def invoke_callback(
        self,
        credentials=None,
        exchange_error=None,
        profile_error=None,
    ):
        client = TestClient(main.app, base_url="http://127.0.0.1:8000")
        binding, _ = oauth.create_browser_binding()
        state, _ = oauth.create_authorization_state()
        client.cookies.set(oauth.OAUTH_COOKIE_NAME, binding)
        session = OAuthBrowserFlowTests.Session({"id": "consumed-state"})

        async def fake_get_session():
            yield session

        exchange_patch = patch.object(
            main,
            "exchange_authorization_code",
            return_value=credentials,
            side_effect=exchange_error,
        )
        profile_patch = patch.object(
            main,
            "gmail_primary_address",
            return_value="user@example.com",
            side_effect=profile_error,
        )
        with patch.object(
            main.settings,
            "google_oauth_redirect_uri",
            self.callback_uri,
        ), patch.object(
            main,
            "get_session",
            fake_get_session,
        ), exchange_patch, profile_patch:
            response = client.get(
                "/oauth/google/callback",
                params={
                    "state": state,
                    "code": "authorization-code-sensitive",
                },
            )
        return response

    def assert_safe_failure(self, response, log_output, stage, exception_type):
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json(),
            {"detail": {"status": "oauth_exchange_failed"}},
        )
        self.assertEqual(len(log_output.output), 1)
        log_entry = log_output.output[0]
        self.assertIn(f"stage={stage}", log_entry)
        self.assertIn(f"exception_type={exception_type}", log_entry)
        for sensitive_value in (
            "authorization-code-sensitive",
            "sensitive-exception-detail",
            "sensitive-profile-detail",
            "refresh-token-sensitive",
        ):
            self.assertNotIn(sensitive_value, log_entry)
            self.assertNotIn(sensitive_value, response.text)

    def test_exchange_failure_logs_only_stage_and_root_exception_type(self):
        failure = oauth.OAuthStateError("sensitive-exception-detail")
        failure.__cause__ = Timeout("authorization-code-sensitive")

        with self.assertLogs("uvicorn.error", level="WARNING") as log_output:
            response = self.invoke_callback(exchange_error=failure)

        self.assert_safe_failure(
            response,
            log_output,
            "authorization_code_exchange",
            "Timeout",
        )

    def test_missing_refresh_token_logs_its_own_failure_stage(self):
        credentials = Mock(refresh_token=None)

        with self.assertLogs("uvicorn.error", level="WARNING") as log_output:
            response = self.invoke_callback(credentials=credentials)

        self.assert_safe_failure(
            response,
            log_output,
            "missing_refresh_token",
            "OAuthRefreshTokenMissingError",
        )

    def test_gmail_profile_failure_logs_its_own_failure_stage(self):
        credentials = Mock(refresh_token="refresh-token-sensitive")
        failure = oauth.OAuthStateError("sensitive-profile-detail")

        with self.assertLogs("uvicorn.error", level="WARNING") as log_output:
            response = self.invoke_callback(
                credentials=credentials,
                profile_error=failure,
            )

        self.assert_safe_failure(
            response,
            log_output,
            "gmail_profile_verification",
            "OAuthStateError",
        )


class AccessLogRedactionTests(unittest.TestCase):
    def test_uvicorn_access_logs_redact_query_and_preserve_operational_fields(self):
        install_uvicorn_access_log_filter()
        access_logger = logging.getLogger("uvicorn.access")
        log_output = io.StringIO()
        handler = logging.StreamHandler(log_output)
        handler.setFormatter(logging.Formatter("%(message)s"))
        original_propagate = access_logger.propagate
        access_logger.propagate = False
        access_logger.addHandler(handler)
        record = logging.LogRecord(
            name="uvicorn.access",
            level=logging.INFO,
            pathname="uvicorn/protocols/http/h11_impl.py",
            lineno=473,
            msg='%s - "%s %s HTTP/%s" %d',
            args=(
                "127.0.0.1:54321",
                "GET",
                "/oauth/google/callback?code=authorization-code-secret&state=oauth-state-secret",
                "1.1",
                400,
            ),
            exc_info=None,
        )

        try:
            access_logger.handle(record)
            formatted = log_output.getvalue()
        finally:
            access_logger.removeHandler(handler)
            access_logger.propagate = original_propagate
            handler.close()
            log_output.close()

        self.assertIn("/oauth/google/callback", formatted)
        self.assertIn("GET", formatted)
        self.assertIn("400", formatted)
        self.assertNotIn("authorization-code-secret", formatted)
        self.assertNotIn("oauth-state-secret", formatted)

    def test_filter_is_installed_once_on_uvicorn_access_logger(self):
        access_logger = logging.getLogger("uvicorn.access")
        original_filters = list(access_logger.filters)
        try:
            access_logger.filters = [
                log_filter
                for log_filter in access_logger.filters
                if not isinstance(log_filter, QueryStringRedactingFilter)
            ]
            install_uvicorn_access_log_filter()
            install_uvicorn_access_log_filter()
            self.assertEqual(
                sum(
                    isinstance(log_filter, QueryStringRedactingFilter)
                    for log_filter in access_logger.filters
                ),
                1,
            )
        finally:
            access_logger.filters = original_filters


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
        account_id = uuid4()
        select_session = Mock()
        select_session.commit = AsyncMock()
        select_session.rollback = AsyncMock()

        class AccountRows:
            def all(self):
                return [{
                    "id": account_id,
                    "encrypted_refresh_token": "encrypted-token",
                }]

            def first(self):
                return {"is_active": True, "encrypted_refresh_token": "encrypted-token"}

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

        sessions = iter((select_session, select_session, update_session))

        async def fake_get_session():
            yield next(sessions)

        with patch.object(main, "get_session", fake_get_session), patch.object(
            main,
            "revoke_credentials",
        ) as revoke:
            http_response = StarletteResponse()
            response = await main.revoke_google_oauth(
                authenticated_request(account_id),
                http_response,
            )

        revoke.assert_called_once_with("encrypted-token")
        self.assertEqual(response, {"status": "disconnected"})
        select_session.commit.assert_awaited_once()
        update_session.commit.assert_awaited_once()
        select_statement = str(select_session.execute.await_args.args[0])
        self.assertIn("WHERE id = :account_id", select_statement)
        self.assertNotIn("is_active = TRUE", select_statement)
        self.assertIn("messagemind_session", http_response.headers["set-cookie"])


class OAuthRevocationRouteTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.account_id = uuid4()
        self.response = None

    def make_request(self):
        return authenticated_request(self.account_id)

    class Result:
        def __init__(self, rows=None, first=None):
            self.rows = rows or []
            self.first_row = first

        def mappings(self):
            return self

        def all(self):
            return self.rows

        def first(self):
            return self.first_row or (self.rows[0] if self.rows else None)

    class Session:
        def __init__(
            self,
            rows=None,
            first=None,
            execute_error=None,
            commit_error=None,
        ):
            self.result = OAuthRevocationRouteTests.Result(rows, first)
            self.execute_error = execute_error
            self.commit_error = commit_error
            self.execute_calls = []
            self.commits = 0
            self.rollbacks = 0

        async def execute(self, statement, parameters=None):
            self.execute_calls.append((str(statement), parameters))
            if self.execute_error:
                raise self.execute_error
            if "SELECT id, encrypted_refresh_token" in str(statement):
                requested_account = parameters["account_id"]
                matching_rows = [
                    row
                    for row in self.result.rows
                    if row["id"] == requested_account
                ]
                return OAuthRevocationRouteTests.Result(rows=matching_rows)
            return self.result

        async def commit(self):
            self.commits += 1
            if self.commit_error:
                raise self.commit_error

        async def rollback(self):
            self.rollbacks += 1

    async def invoke_with_sessions(self, sessions, revoke_side_effect=None):
        iterator = iter([sessions[0], *sessions])

        async def fake_get_session():
            yield next(iterator)

        with patch.object(main, "get_session", side_effect=fake_get_session):
            with patch.object(
                main,
                "revoke_credentials",
                side_effect=revoke_side_effect,
            ) as revoke:
                self.revoke_mock = revoke
                self.response = StarletteResponse()
                result = await main.revoke_google_oauth(
                    self.make_request(),
                    self.response,
                )
        return result, revoke

    async def test_missing_account_does_not_contact_google(self):
        session = self.Session(rows=[])
        with self.assertRaises(HTTPException) as raised:
            await self.invoke_with_sessions([session])
        self.assertEqual(raised.exception.status_code, 401)
        self.assertEqual(raised.exception.detail, {"status": "application_session_required"})
        self.assertEqual(session.rollbacks, 1)
        self.revoke_mock.assert_not_called()

    async def test_account_lookup_is_scoped_to_signed_session(self):
        session = self.Session(
            rows=[
                {
                    "id": uuid4(),
                    "encrypted_refresh_token": "unrelated-token",
                },
            ]
        )
        with self.assertRaises(HTTPException) as raised:
            await self.invoke_with_sessions([session])
        self.assertEqual(raised.exception.status_code, 404)
        self.assertEqual(
            session.execute_calls[0][1]["account_id"],
            self.account_id,
        )
        self.assertEqual(session.rollbacks, 2)
        self.revoke_mock.assert_not_called()

    async def test_google_revocation_failure_preserves_local_account(self):
        session = self.Session(
            rows=[
                {
                    "id": self.account_id,
                    "encrypted_refresh_token": "encrypted-token",
                }
            ]
        )
        with self.assertRaises(HTTPException) as raised:
            await self.invoke_with_sessions(
                [session],
                revoke_side_effect=oauth.OAuthStateError("network timeout"),
            )
        self.assertEqual(raised.exception.status_code, 502)
        self.assertEqual(
            raised.exception.detail,
            {"status": "revocation_not_confirmed"},
        )
        self.assertEqual(len(session.execute_calls), 2)
        self.assertEqual(session.commits, 1)

    async def test_inactive_account_with_stored_token_can_retry_revocation(self):
        for _ in range(2):
            inactive = self.Session(rows=[{
                "id": self.account_id,
                "is_active": False,
                "encrypted_refresh_token": "encrypted-token",
            }])
            with self.assertRaises(HTTPException) as raised:
                await self.invoke_with_sessions(
                    [inactive],
                    revoke_side_effect=oauth.OAuthStateError("Google unavailable"),
                )
            self.assertEqual(raised.exception.status_code, 502)
            self.revoke_mock.assert_called_once_with("encrypted-token")

    async def test_database_update_failure_after_remote_success_is_explicit(self):
        lookup = self.Session(
            rows=[
                {
                    "id": self.account_id,
                    "encrypted_refresh_token": "encrypted-token",
                }
            ]
        )
        update = self.Session(
            first={"id": self.account_id},
            commit_error=main.SQLAlchemyError("private database detail"),
        )
        with self.assertRaises(HTTPException) as raised:
            await self.invoke_with_sessions(
                [lookup, update],
                revoke_side_effect=None,
            )
        self.assertEqual(raised.exception.status_code, 503)
        self.assertEqual(
            raised.exception.detail,
            {"status": "remote_revoked_local_disconnect_unconfirmed"},
        )
        self.assertEqual(lookup.commits, 1)
        self.assertEqual(update.rollbacks, 1)
        self.assertNotIn("private database detail", str(raised.exception.detail))
        update_statement, update_parameters = update.execute_calls[0]
        self.assertIn(
            "encrypted_refresh_token = :encrypted_refresh_token",
            update_statement,
        )
        self.assertEqual(
            update_parameters["encrypted_refresh_token"],
            "encrypted-token",
        )

    async def test_database_update_statement_failure_after_remote_success(self):
        lookup = self.Session(
            rows=[
                {
                    "id": self.account_id,
                    "encrypted_refresh_token": "encrypted-token",
                }
            ]
        )
        update = self.Session(
            execute_error=main.SQLAlchemyError("private database detail")
        )
        with self.assertRaises(HTTPException) as raised:
            await self.invoke_with_sessions([lookup, update])
        self.assertEqual(raised.exception.status_code, 503)
        self.assertEqual(
            raised.exception.detail,
            {"status": "remote_revoked_local_disconnect_unconfirmed"},
        )
        self.assertEqual(update.rollbacks, 1)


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
    def test_refresh_decrypts_stored_token_before_refresh(self):
        refresh_token = "stored-refresh-token"
        encrypted = oauth.encrypt_refresh_token(refresh_token)

        with patch.object(oauth.Credentials, "refresh") as refresh, patch.object(
            oauth,
            "Request",
        ) as request:
            credentials = oauth.refresh_credentials(encrypted)

        self.assertEqual(credentials.refresh_token, refresh_token)
        refresh.assert_called_once_with(request.return_value)
        self.assertEqual(credentials.scopes, [oauth.GMAIL_READONLY_SCOPE])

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

    def test_revocation_accepts_only_exact_invalid_token_response(self):
        encrypted = oauth.encrypt_refresh_token("refresh-token")
        response = Mock(ok=False, status_code=400)
        response.json.return_value = {"error": "invalid_token"}
        with patch("app.oauth.requests.post", return_value=response):
            oauth.revoke_credentials(encrypted)

    def test_revocation_does_not_accept_other_google_errors_or_invalid_token_shapes(self):
        encrypted = oauth.encrypt_refresh_token("refresh-token")
        for status_code, payload in (
            (400, {"error": "invalid_request"}),
            (401, {"error": "invalid_token"}),
            (400, {"error": ["invalid_token"]}),
        ):
            response = Mock(ok=False, status_code=status_code)
            response.json.return_value = payload
            with self.subTest(status_code=status_code, payload=payload):
                with patch("app.oauth.requests.post", return_value=response):
                    with self.assertRaises(oauth.OAuthStateError):
                        oauth.revoke_credentials(encrypted)

    def test_revocation_timeout_is_safe_without_automatic_retry(self):
        encrypted = oauth.encrypt_refresh_token("refresh-token")
        with patch(
            "app.oauth.requests.post",
            side_effect=Timeout("timeout"),
        ) as request:
            with self.assertRaises(oauth.OAuthStateError):
                oauth.revoke_credentials(encrypted)
        request.assert_called_once()

    def test_repeated_revocation_is_sent_once_per_explicit_call(self):
        encrypted = oauth.encrypt_refresh_token("refresh-token")
        with patch("app.oauth.requests.post", return_value=Mock(ok=True)) as request:
            oauth.revoke_credentials(encrypted)
            oauth.revoke_credentials(encrypted)
        self.assertEqual(request.call_count, 2)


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
