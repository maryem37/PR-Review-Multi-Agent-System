"""FastAPI application entry point."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from arq import create_pool
from arq.connections import RedisSettings
from fastapi import FastAPI

from backend.app.approvals import router as approval_router
from backend.app.config import Settings
from backend.app.webhooks import router as webhook_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = Settings.from_env()
    pool = await create_pool(RedisSettings.from_dsn(settings.redis_url)) if settings.redis_url else None
    app.state.arq = pool
    try:
        yield
    finally:
        if pool is not None:
            await pool.aclose()

settings = Settings.from_env()
app = FastAPI(title=settings.app_name, lifespan=lifespan)
app.include_router(webhook_router)
app.include_router(approval_router)


@app.get("/health", tags=["health"])
def health() -> dict[str, str]:
    return {"status": "ok"}
