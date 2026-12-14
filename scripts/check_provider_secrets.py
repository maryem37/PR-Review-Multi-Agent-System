"""Check required service settings and report safe Tiger/Redis diagnostics."""

import asyncio
import json
import logging
import os
import re
import socket
import ssl
import sys
from collections.abc import Mapping
from urllib.parse import unquote, urlsplit

from arq import create_pool
from arq.connections import RedisSettings
import pg8000.dbapi


REQUIRED_VARIABLES = (
    "TIGER_DATABASE_URL",
    "REDIS_URL",
    "MODEL_API_KEY",
    "GITHUB_APP_ID",
    "GITHUB_APP_PRIVATE_KEY",
    "GITHUB_WEBHOOK_SECRET",
    "GITHUB_TEST_REPOSITORY",
)
REQUIRED_EXTENSIONS = ("vector", "vectorscale", "timescaledb")
PROVIDER_RUNTIME_ENVIRONMENT = (
    "credentials configured outside the repository in local or hosted secret settings"
)
_REPOSITORY_NAME = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class _URLSchemeError(ValueError):
    pass


class _HealthQueryError(RuntimeError):
    pass


def _default_ssl_context() -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    return context


def _exception_chain(error: Exception) -> list[Exception]:
    chain: list[Exception] = []
    current: Exception | None = error
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        chain.append(current)
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return chain


def _failure_category(error: Exception) -> str:
    chain = _exception_chain(error)
    names = " ".join(type(item).__name__.lower() for item in chain)
    messages = " ".join(str(item).lower() for item in chain)
    sqlstates = [str(getattr(item, "sqlstate", "") or "") for item in chain]

    if any(isinstance(item, _URLSchemeError) for item in chain):
        return "url_scheme"
    if any(isinstance(item, _HealthQueryError) for item in chain):
        return "health_query"
    if any(state.startswith("28") for state in sqlstates) or any(
        marker in names for marker in ("authentication", "invalidpassword", "noauth", "wrongpass")
    ) or any(
        marker in messages
        for marker in ("password authentication failed", "invalid username-password", "noauth", "wrongpass")
    ):
        return "authentication"
    if any(isinstance(item, socket.gaierror) for item in chain) or any(
        marker in messages
        for marker in (
            "could not translate host name",
            "name or service not known",
            "temporary failure in name resolution",
            "nodename nor servname",
        )
    ):
        return "host_not_found"
    if any(isinstance(item, (TimeoutError, asyncio.TimeoutError, socket.timeout)) for item in chain) or any(
        marker in messages for marker in ("timeout expired", "timed out", "timeout")
    ):
        return "timeout"
    if any(isinstance(item, ssl.SSLError) for item in chain) or any(
        marker in messages for marker in ("ssl", "tls", "certificate verify failed")
    ):
        return "ssl"
    return "other"


def _check_tiger_cloud(database_url: str) -> tuple[tuple[str, ...], Exception | None]:
    parsed = urlsplit(database_url)
    if parsed.scheme not in ("postgres", "postgresql") or not parsed.hostname:
        raise _URLSchemeError("unsupported database URL scheme")

    connection = pg8000.dbapi.connect(
        user=unquote(parsed.username or ""),
        password=unquote(parsed.password or ""),
        host=parsed.hostname,
        port=parsed.port or 5432,
        database=unquote(parsed.path.lstrip("/")),
        ssl_context=_default_ssl_context(),
        timeout=5,
    )
    try:
        cursor = connection.cursor()
        try:
            cursor.execute("SELECT 1")
            row = cursor.fetchone()
            if row is None or tuple(row) != (1,):
                raise _HealthQueryError("Tiger Cloud health query failed")
            try:
                cursor.execute(
                    "SELECT name FROM pg_available_extensions "
                    "WHERE name IN ('vector', 'vectorscale', 'timescaledb')"
                )
                rows = cursor.fetchall()
            except Exception as error:
                return (), error
        finally:
            cursor.close()
    finally:
        connection.close()
    return tuple(sorted(row[0] for row in rows)), None


async def _check_redis(redis_url: str) -> None:
    pool = await create_pool(RedisSettings.from_dsn(redis_url))
    try:
        await pool.ping()
    finally:
        await pool.aclose()


def _check_redis_sync(redis_url: str) -> None:
    if not redis_url.lower().startswith("rediss://"):
        raise _URLSchemeError("Redis URL must use rediss")
    previous_disable = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        asyncio.run(_check_redis(redis_url))
    finally:
        logging.disable(previous_disable)


def check_provider_secrets(environ: Mapping[str, str] | None = None) -> int:
    """Run independent checks and emit no credentials, DSNs, or exception text."""
    env = os.environ if environ is None else environ
    missing = [name for name in REQUIRED_VARIABLES if not env.get(name, "").strip()]
    if missing:
        print(
            json.dumps({"status": "invalid_configuration", "missing_variables": missing}),
            file=sys.stderr,
        )
        return 1

    if not env["GITHUB_APP_ID"].isdigit() or not _REPOSITORY_NAME.fullmatch(
        env["GITHUB_TEST_REPOSITORY"].strip()
    ):
        print(json.dumps({"status": "invalid_configuration", "category": "other"}), file=sys.stderr)
        return 1

    checks: dict[str, object] = {
        "tiger_cloud": {"status": "not_checked"},
        "redis": {"status": "not_checked"},
        "extensions": {
            "status": "not_checked",
            "required": list(REQUIRED_EXTENSIONS),
            "available": [],
            "missing": [],
        },
    }

    try:
        available_extensions, extension_error = _check_tiger_cloud(env["TIGER_DATABASE_URL"])
    except Exception as error:
        checks["tiger_cloud"] = {"status": "failed", "category": _failure_category(error)}
    else:
        checks["tiger_cloud"] = {"status": "passed"}
        if extension_error is not None:
            checks["extensions"] = {
                "status": "failed",
                "category": _failure_category(extension_error),
                "required": list(REQUIRED_EXTENSIONS),
            }
        else:
            missing_extensions = sorted(set(REQUIRED_EXTENSIONS) - set(available_extensions))
            checks["extensions"] = {
                "status": "failed" if missing_extensions else "passed",
                "required": list(REQUIRED_EXTENSIONS),
                "available": list(available_extensions),
                "missing": missing_extensions,
            }

    try:
        _check_redis_sync(env["REDIS_URL"])
    except Exception as error:
        checks["redis"] = {"status": "failed", "category": _failure_category(error)}
    else:
        checks["redis"] = {"status": "passed"}

    passed = all(
        check.get("status") == "passed"
        for check in checks.values()
        if isinstance(check, dict)
    )
    print(
        json.dumps(
            {
                "build": "pr-review-agent/0.1.0",
                "environment": PROVIDER_RUNTIME_ENVIRONMENT,
                "endpoint": "provider-connectivity",
                "checks": checks,
                "source_hash": os.environ.get("GENESIS_SOURCE_HASH", ""),
            }
        )
    )
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(check_provider_secrets())
