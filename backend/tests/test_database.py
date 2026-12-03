import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

TEST_DATABASE_ENV = {
    "POSTGRES_DB": "test_database",
    "POSTGRES_USER": "test_user",
    "POSTGRES_PASSWORD": "test_password",
    "POSTGRES_HOST": "localhost",
    "POSTGRES_PORT": "5432",
}


def load_application_modules():
    with patch.dict(os.environ, TEST_DATABASE_ENV):
        from fastapi import HTTPException
        from sqlalchemy.exc import OperationalError

        from app.config import Settings
        from app.main import database_health_check

    return HTTPException, OperationalError, Settings, database_health_check


HTTPException, OperationalError, Settings, database_health_check = (
    load_application_modules()
)


def settings_from_env_file(env_file):
    with patch.dict(os.environ, {}, clear=False):
        for key in TEST_DATABASE_ENV:
            os.environ.pop(key, None)
        return Settings(_env_file=env_file)


class FakeConnection:
    def __init__(self):
        self.statement = None

    async def execute(self, statement):
        self.statement = str(statement)


class ConnectionContext:
    def __init__(self, connection):
        self.connection = connection

    async def __aenter__(self):
        return self.connection

    async def __aexit__(self, exc_type, exc_value, traceback):
        return False


class FakeEngine:
    def __init__(self, connection=None, error=None):
        self.connection = connection
        self.error = error

    def connect(self):
        if self.error is not None:
            raise self.error
        return ConnectionContext(self.connection)


class DatabaseSettingsTests(unittest.TestCase):
    def test_loads_env_file_and_builds_url_without_exposing_password(self):
        password = "p@ss:/word%value"
        env_content = "\n".join(
            (
                "POSTGRES_DB=message mind",
                "POSTGRES_USER=student@example",
                f"POSTGRES_PASSWORD={password}",
                "POSTGRES_HOST=127.0.0.1",
                "POSTGRES_PORT=5433",
            )
        )

        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / ".env"
            env_file.write_text(env_content, encoding="utf-8")
            settings = settings_from_env_file(env_file)

        url = settings.database_url()
        self.assertEqual(url.drivername, "postgresql+asyncpg")
        self.assertEqual(url.database, "message mind")
        self.assertEqual(url.username, "student@example")
        self.assertEqual(url.password, password)
        self.assertEqual(url.host, "127.0.0.1")
        self.assertEqual(url.port, 5433)
        self.assertNotIn(password, str(url))
        self.assertNotIn(password, repr(settings))

    def test_rejects_invalid_port(self):
        env_content = "\n".join(
            (
                "POSTGRES_DB=message_mind",
                "POSTGRES_USER=test_user",
                "POSTGRES_PASSWORD=test_password",
                "POSTGRES_PORT=not-a-port",
            )
        )

        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / ".env"
            env_file.write_text(env_content, encoding="utf-8")

            with self.assertRaises(ValidationError):
                settings_from_env_file(env_file)


class DatabaseHealthTests(unittest.IsolatedAsyncioTestCase):
    async def test_executes_select_one_and_returns_healthy(self):
        connection = FakeConnection()
        with patch("app.main.engine", FakeEngine(connection=connection)):
            response = await database_health_check()

        self.assertEqual(connection.statement, "SELECT 1")
        self.assertEqual(
            response,
            {"status": "healthy", "database": "available"},
        )

    async def test_returns_sanitized_503_for_database_error(self):
        error = OperationalError(
            "SELECT 1",
            {},
            RuntimeError("sensitive-connection-detail"),
        )
        with patch("app.main.engine", FakeEngine(error=error)):
            with self.assertRaises(HTTPException) as raised:
                await database_health_check()

        self.assertEqual(raised.exception.status_code, 503)
        self.assertEqual(
            raised.exception.detail,
            {"status": "unhealthy", "database": "unavailable"},
        )
        self.assertNotIn(
            "sensitive-connection-detail",
            str(raised.exception.detail),
        )

    async def test_returns_sanitized_503_for_connection_refused(self):
        error = ConnectionRefusedError("sensitive-connection-detail")
        with patch("app.main.engine", FakeEngine(error=error)):
            with self.assertRaises(HTTPException) as raised:
                await database_health_check()

        self.assertEqual(raised.exception.status_code, 503)
        self.assertEqual(
            raised.exception.detail,
            {"status": "unhealthy", "database": "unavailable"},
        )
        self.assertNotIn(
            "sensitive-connection-detail",
            str(raised.exception.detail),
        )


if __name__ == "__main__":
    unittest.main()
