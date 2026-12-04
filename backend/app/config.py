from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from urllib.parse import urlsplit

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    postgres_db: str
    postgres_user: str
    postgres_password: SecretStr
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    google_oauth_client_id: str | None = None
    google_oauth_client_secret: SecretStr | None = None
    google_oauth_redirect_uri: str = "http://127.0.0.1:8000/oauth/google/callback"
    oauth_token_encryption_key: SecretStr | None = None
    oauth_cookie_secure: bool = False
    frontend_origin: str = "http://127.0.0.1:5173"
    classification_model_path: Path | None = None
    classification_timezone: str = "UTC"

    @field_validator("google_oauth_redirect_uri")
    @classmethod
    def validate_google_oauth_redirect_uri(cls, value: str) -> str:
        try:
            parsed = urlsplit(value)
        except ValueError as exc:
            raise ValueError("Google OAuth redirect URI is malformed") from exc
        if parsed.scheme not in {"http", "https"}:
            raise ValueError("Google OAuth redirect URI must use HTTP or HTTPS")
        if not parsed.hostname:
            raise ValueError("Google OAuth redirect URI must include a host")
        if parsed.username or parsed.password:
            raise ValueError("Google OAuth redirect URI must not include credentials")
        if parsed.query or parsed.fragment:
            raise ValueError("Google OAuth redirect URI must not include query or fragment")
        if parsed.scheme == "http" and parsed.hostname not in {
            "localhost",
            "127.0.0.1",
            "::1",
        }:
            raise ValueError("HTTP OAuth redirects are only allowed on loopback")
        return value

    @field_validator("frontend_origin")
    @classmethod
    def validate_frontend_origin(cls, value: str) -> str:
        try:
            parsed = urlsplit(value)
        except ValueError as exc:
            raise ValueError("Frontend origin is malformed") from exc
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("Frontend origin must use HTTP or HTTPS and include a host")
        if parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
            raise ValueError("Frontend origin must contain only scheme, host, and port")
        if parsed.scheme == "http" and parsed.hostname not in {
            "localhost",
            "127.0.0.1",
            "::1",
        }:
            raise ValueError("HTTP frontend origins are only allowed on loopback")
        return value

    @field_validator("oauth_token_encryption_key")
    @classmethod
    def validate_oauth_token_encryption_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        key = value.get_secret_value().strip()
        try:
            from cryptography.fernet import Fernet

            Fernet(key.encode("ascii"))
        except (ValueError, UnicodeEncodeError) as exc:
            raise ValueError("OAuth token encryption key must be a valid Fernet key") from exc
        return value

    @field_validator("classification_timezone")
    @classmethod
    def validate_classification_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("classification timezone must be a valid IANA timezone") from exc
        return value

    def database_url(self) -> URL:
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


settings = Settings()
