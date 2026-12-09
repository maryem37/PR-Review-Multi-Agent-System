"""FastAPI application entry point."""

from fastapi import FastAPI

from backend.app.config import Settings

settings = Settings.from_env()
app = FastAPI(title=settings.app_name)


@app.get("/health", tags=["health"])
def health() -> dict[str, str]:
    return {"status": "ok"}
