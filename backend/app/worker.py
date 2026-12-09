"""ARQ worker entry point for pull request review jobs."""

from typing import Any

from arq.connections import RedisSettings

from backend.app.config import Settings
from backend.app.queue import DELIVERY_TTL_SECONDS


async def process_pull_request(ctx: dict[str, Any], event: dict[str, Any]) -> None:
    """ARQ hook; review orchestration is added by the REVIEW task."""
    return None


_settings = Settings.from_env()
_redis_url = _settings.redis_url or "redis://localhost:6379/0"


class WorkerSettings:
    functions = [process_pull_request]
    redis_settings = RedisSettings.from_dsn(_redis_url)
    keep_result = DELIVERY_TTL_SECONDS
