"""Check required service settings and test read-only Tiger/Redis connectivity."""

import asyncio
import json
import os
import re
import sys
from collections.abc import Mapping

from arq import create_pool
from arq.connections import RedisSettings


REQUIRED_VARIABLES = (
    "TIGER_DATABASE_URL",
    "REDIS_URL",
    "MODEL_API_KEY",
    "GITHUB_APP_ID",
    "GITHUB_APP_PRIVATE_KEY",
    "GITHUB_WEBHOOK_SECRET",
    "GITHUB_TEST_REPOSITORY",
)
_REPOSITORY_NAME = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def _check_tiger_cloud(database_url: str) -> None:
    import psycopg

    with psycopg.connect(database_url, connect_timeout=5) as connection:
        row = connection.execute("SELECT 1").fetchone()
        if row != (1,):
            raise RuntimeError("Tiger Cloud did not return a successful health check")


async def _check_redis(redis_url: str) -> None:
    pool = await create_pool(RedisSettings.from_dsn(redis_url))
    try:
        await pool.ping()
    finally:
        await pool.aclose()


def _check_redis_sync(redis_url: str) -> None:
    asyncio.run(_check_redis(redis_url))


def check_provider_secrets(environ: Mapping[str, str] | None = None) -> int:
    """Return a safe exit code; never include a secret or DSN in output."""
    env = os.environ if environ is None else environ
    missing = [name for name in REQUIRED_VARIABLES if not env.get(name, "").strip()]
    if missing:
        print(
            "Missing required environment variables: " + ", ".join(missing),
            file=sys.stderr,
        )
        return 1

    if not env["GITHUB_APP_ID"].isdigit():
        print("GITHUB_APP_ID must contain only digits.", file=sys.stderr)
        return 1
    if not _REPOSITORY_NAME.fullmatch(env["GITHUB_TEST_REPOSITORY"].strip()):
        print("GITHUB_TEST_REPOSITORY must use owner/repository format.", file=sys.stderr)
        return 1

    try:
        _check_tiger_cloud(env["TIGER_DATABASE_URL"])
    except Exception:
        print(
            "Tiger Cloud connectivity check failed; credentials and connection details were not printed.",
            file=sys.stderr,
        )
        return 1

    try:
        _check_redis_sync(env["REDIS_URL"])
    except Exception:
        print(
            "Redis connectivity check failed; credentials and connection details were not printed.",
            file=sys.stderr,
        )
        return 1

    print(
        json.dumps(
            {
                "build": "pr-review-agent/0.1.0",
                "environment": "credentials configured outside the repository in local or hosted secret settings",
                "endpoint": "Tiger Cloud PostgreSQL and test Redis",
                "source_hash": os.environ.get("GENESIS_SOURCE_HASH", ""),
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(check_provider_secrets())
