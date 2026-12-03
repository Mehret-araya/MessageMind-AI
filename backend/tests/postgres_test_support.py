import ipaddress
import os

from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.exc import ArgumentError


TEST_DATABASE_URL_ENV = "MESSAGEMIND_TEST_DATABASE_URL"


def isolated_test_database_url() -> URL | None:
    value = os.environ.get(TEST_DATABASE_URL_ENV)
    if not value:
        return None
    try:
        url = make_url(value)
    except ArgumentError as exc:
        raise RuntimeError("Dedicated PostgreSQL test URL is malformed") from exc

    host = url.host or ""
    try:
        loopback_host = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback_host = host.lower() == "localhost"
    if (
        url.drivername != "postgresql+asyncpg"
        or not loopback_host
        or not url.database
        or not url.database.lower().endswith("_test")
        or url.query
    ):
        raise RuntimeError(
            "PostgreSQL integration tests require a loopback asyncpg database "
            "whose name ends with _test"
        )
    return url


def create_isolated_test_engine() -> AsyncEngine | None:
    url = isolated_test_database_url()
    if url is None:
        return None
    return create_async_engine(url, pool_pre_ping=True)
