import base64
import hashlib
import hmac
import json
import time
from uuid import UUID

from .config import settings


APP_SESSION_COOKIE_NAME = "messagemind_session"
APP_SESSION_TTL_SECONDS = 24 * 60 * 60
_SESSION_DOMAIN = b"messagemind-browser-session-v1"


class AppSessionConfigurationError(RuntimeError):
    pass


def _signing_key() -> bytes:
    encryption_key = settings.oauth_token_encryption_key
    if encryption_key is None:
        raise AppSessionConfigurationError
    try:
        key_material = encryption_key.get_secret_value().strip().encode("ascii")
    except UnicodeEncodeError as exc:
        raise AppSessionConfigurationError from exc
    return hmac.new(key_material, _SESSION_DOMAIN, hashlib.sha256).digest()


def _encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _decode(value: str) -> bytes:
    padded = value + "=" * (-len(value) % 4)
    return base64.b64decode(padded.encode("ascii"), altchars=b"-_", validate=True)


def create_app_session(account_id: UUID | str, *, now: int | None = None) -> str:
    try:
        account_uuid = UUID(str(account_id))
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("account_id must be a UUID") from exc
    issued_at = int(time.time()) if now is None else now
    payload = json.dumps(
        {
            "v": 1,
            "sub": str(account_uuid),
            "iat": issued_at,
            "exp": issued_at + APP_SESSION_TTL_SECONDS,
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    encoded_payload = _encode(payload)
    signature = hmac.new(
        _signing_key(),
        encoded_payload.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return f"{encoded_payload}.{_encode(signature)}"


def validate_app_session(token: str | None, *, now: int | None = None) -> UUID | None:
    if not isinstance(token, str) or len(token) > 2048:
        return None
    try:
        encoded_payload, encoded_signature = token.split(".", maxsplit=1)
        supplied_signature = _decode(encoded_signature)
        expected_signature = hmac.new(
            _signing_key(),
            encoded_payload.encode("ascii"),
            hashlib.sha256,
        ).digest()
        if not hmac.compare_digest(supplied_signature, expected_signature):
            return None
        payload = json.loads(_decode(encoded_payload))
        account_id = UUID(payload["sub"])
        issued_at = payload["iat"]
        expires_at = payload["exp"]
        current_time = int(time.time()) if now is None else now
        if (
            payload["v"] != 1
            or type(issued_at) is not int
            or type(expires_at) is not int
            or issued_at < 0
            or issued_at > current_time + 30
            or expires_at - issued_at != APP_SESSION_TTL_SECONDS
            or expires_at <= current_time
        ):
            return None
        return account_id
    except (
        AppSessionConfigurationError,
        AttributeError,
        KeyError,
        TypeError,
        UnicodeError,
        ValueError,
        json.JSONDecodeError,
    ):
        return None
