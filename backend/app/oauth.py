import base64
import hashlib
import hmac
import secrets
import re
import binascii

from cryptography.fernet import Fernet, InvalidToken
from google.auth.transport.requests import Request
from google.auth.exceptions import RefreshError
from google.auth.exceptions import TransportError
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from oauthlib.oauth2 import OAuth2Error
from pydantic import SecretStr
import requests
from requests import RequestException

from .config import settings


GMAIL_READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
GMAIL_API_SCOPES = (GMAIL_READONLY_SCOPE,)
STATE_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
PKCE_VERIFIER_PATTERN = re.compile(r"[A-Za-z0-9._~-]{43,128}")
OAUTH_COOKIE_NAME = "messagemind_oauth_binding"
OAUTH_STATE_TTL_SECONDS = 600


class OAuthConfigurationError(RuntimeError):
    pass


class OAuthStateError(RuntimeError):
    pass


class OAuthRefreshTokenMissingError(OAuthStateError):
    pass


def _is_configured(value: str | SecretStr | None) -> bool:
    if isinstance(value, SecretStr):
        return bool(value.get_secret_value().strip())
    return bool(value and value.strip())


def missing_oauth_settings() -> tuple[str, ...]:
    required_settings = (
        ("GOOGLE_OAUTH_CLIENT_ID", settings.google_oauth_client_id),
        ("GOOGLE_OAUTH_CLIENT_SECRET", settings.google_oauth_client_secret),
        ("OAUTH_TOKEN_ENCRYPTION_KEY", settings.oauth_token_encryption_key),
    )
    return tuple(
        name for name, value in required_settings if not _is_configured(value)
    )


def _require_oauth_configuration() -> tuple[str, str]:
    client_id = settings.google_oauth_client_id
    client_secret = settings.google_oauth_client_secret
    encryption_key = settings.oauth_token_encryption_key
    if not client_id or not client_id.strip():
        raise OAuthConfigurationError("Google OAuth is not configured")
    if client_secret is None or not client_secret.get_secret_value().strip():
        raise OAuthConfigurationError("Google OAuth is not configured")
    if encryption_key is None or not encryption_key.get_secret_value().strip():
        raise OAuthConfigurationError("OAuth token encryption is not configured")
    return client_id, client_secret.get_secret_value()


def token_cipher() -> Fernet:
    _require_oauth_configuration()
    key = settings.oauth_token_encryption_key.get_secret_value().strip()
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError, binascii.Error) as exc:
        raise OAuthConfigurationError(
            "OAuth token encryption key must be a valid Fernet key"
        ) from exc


def encrypt_refresh_token(refresh_token: str) -> str:
    if not refresh_token:
        raise ValueError("refresh_token is required")
    return token_cipher().encrypt(refresh_token.encode("utf-8")).decode("ascii")


def decrypt_refresh_token(encrypted_refresh_token: str) -> str:
    try:
        return token_cipher().decrypt(
            encrypted_refresh_token.encode("ascii")
        ).decode("utf-8")
    except (InvalidToken, UnicodeEncodeError, ValueError) as exc:
        raise OAuthStateError("Stored OAuth refresh token is invalid") from exc


def create_authorization_state() -> tuple[str, str]:
    state = secrets.token_urlsafe(32)
    return state, hashlib.sha256(state.encode("ascii")).hexdigest()


def create_browser_binding() -> tuple[str, str]:
    binding = secrets.token_urlsafe(32)
    return binding, hashlib.sha256(binding.encode("ascii")).hexdigest()


def validate_authorization_state(state: str | None) -> str:
    if not isinstance(state, str) or not STATE_PATTERN.fullmatch(state):
        raise OAuthStateError("OAuth state is malformed")
    return hashlib.sha256(state.encode("ascii")).hexdigest()


def validate_browser_binding(binding: str | None) -> str:
    if not isinstance(binding, str) or not STATE_PATTERN.fullmatch(binding):
        raise OAuthStateError("OAuth browser binding is malformed")
    return hashlib.sha256(binding.encode("ascii")).hexdigest()


def derive_pkce_code_verifier(state: str, browser_binding: str) -> str:
    validate_authorization_state(state)
    validate_browser_binding(browser_binding)
    digest = hmac.new(
        browser_binding.encode("ascii"),
        state.encode("ascii"),
        hashlib.sha256,
    ).digest()
    verifier = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    if not PKCE_VERIFIER_PATTERN.fullmatch(verifier):
        raise OAuthStateError("OAuth PKCE verifier is malformed")
    return verifier


def validate_authorization_code(code: str | None) -> str:
    if not isinstance(code, str) or not code or len(code) > 4096:
        raise OAuthStateError("Authorization code is missing or malformed")
    if any(character.isspace() or ord(character) < 32 for character in code):
        raise OAuthStateError("Authorization code is malformed")
    return code


def validate_granted_scopes(granted_scopes: object) -> bool:
    if granted_scopes is None:
        return False
    if isinstance(granted_scopes, str):
        scopes = granted_scopes.split()
    elif isinstance(granted_scopes, (list, tuple, set)):
        scopes = [
            scope.strip()
            for scope in granted_scopes
            if isinstance(scope, str) and scope.strip()
        ]
    else:
        return False
    return set(scopes) == {GMAIL_READONLY_SCOPE}


def authorization_url(state: str, code_verifier: str) -> str:
    client_id, client_secret = _require_oauth_configuration()
    if not isinstance(code_verifier, str) or not PKCE_VERIFIER_PATTERN.fullmatch(
        code_verifier
    ):
        raise OAuthStateError("OAuth PKCE verifier is malformed")
    flow = Flow.from_client_config(
        {
            "web": {
                "client_id": client_id,
                "client_secret": client_secret,
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        },
        scopes=list(GMAIL_API_SCOPES),
        state=state,
        code_verifier=code_verifier,
        autogenerate_code_verifier=False,
    )
    flow.redirect_uri = settings.google_oauth_redirect_uri
    url, _ = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="false",
        prompt="consent",
    )
    return url


def exchange_authorization_code(code: str, code_verifier: str) -> Credentials:
    client_id, client_secret = _require_oauth_configuration()
    if not isinstance(code_verifier, str) or not PKCE_VERIFIER_PATTERN.fullmatch(
        code_verifier
    ):
        raise OAuthStateError("OAuth PKCE verifier is malformed")
    flow = Flow.from_client_config(
        {
            "web": {
                "client_id": client_id,
                "client_secret": client_secret,
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        },
        scopes=list(GMAIL_API_SCOPES),
        code_verifier=code_verifier,
        autogenerate_code_verifier=False,
    )
    flow.redirect_uri = settings.google_oauth_redirect_uri
    try:
        flow.fetch_token(code=code)
    except (OAuth2Error, TransportError, RequestException) as exc:
        raise OAuthStateError("Google rejected the authorization code") from exc
    credentials = flow.credentials
    if not validate_granted_scopes(credentials.granted_scopes):
        raise OAuthStateError("Google granted scopes are missing or unexpected")
    if not credentials.refresh_token:
        raise OAuthRefreshTokenMissingError("Google did not return a refresh token")
    return credentials


def refresh_credentials(encrypted_refresh_token: str) -> Credentials:
    client_id, client_secret = _require_oauth_configuration()
    refresh_token = decrypt_refresh_token(encrypted_refresh_token)
    credentials = Credentials(
        None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=list(GMAIL_API_SCOPES),
    )
    try:
        credentials.refresh(Request())
    except (RefreshError, TransportError, RequestException) as exc:
        raise OAuthStateError("Google rejected the stored refresh token") from exc
    return credentials


def revoke_credentials(encrypted_refresh_token: str) -> None:
    refresh_token = decrypt_refresh_token(encrypted_refresh_token)
    try:
        response = requests.post(
            "https://oauth2.googleapis.com/revoke",
            data={"token": refresh_token},
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=10,
        )
    except RequestException as exc:
        raise OAuthStateError("Google revocation request failed") from exc
    if response.status_code == 400:
        try:
            payload = response.json()
        except (ValueError, requests.exceptions.JSONDecodeError):
            payload = None
        if isinstance(payload, dict) and payload.get("error") == "invalid_token":
            return
    if not response.ok:
        raise OAuthStateError("Google rejected the OAuth revocation request")


def gmail_primary_address(credentials: Credentials) -> str:
    try:
        gmail = build("gmail", "v1", credentials=credentials, cache_discovery=False)
        profile = gmail.users().getProfile(userId="me").execute()
    except (HttpError, TransportError, RequestException) as exc:
        raise OAuthStateError("Gmail profile verification failed") from exc
    email_address = profile.get("emailAddress")
    if not isinstance(email_address, str) or not email_address:
        raise OAuthStateError("Google did not return a Gmail address")
    return email_address.strip().lower()
