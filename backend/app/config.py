"""Environment-backed settings; secret values are never included in repr/log summaries."""

from dataclasses import dataclass, field
import os
from collections.abc import Mapping


@dataclass(frozen=True)
class Settings:
    app_name: str = "PR Review Agent"
    environment: str = "development"
    log_level: str = "INFO"
    github_app_id: str | None = None
    github_test_repository: str | None = None
    github_app_private_key: str | None = field(default=None, repr=False)
    github_webhook_secret: str | None = field(default=None, repr=False)
    tiger_database_url: str | None = field(default=None, repr=False)
    redis_url: str | None = field(default=None, repr=False)
    model_api_key: str | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "Settings":
        """Read process environment only; callers may pass a mapping for tests."""
        env = os.environ if environ is None else environ
        return cls(
            app_name=env.get("APP_NAME", "PR Review Agent"),
            environment=env.get("APP_ENV", "development"),
            log_level=env.get("LOG_LEVEL", "INFO").upper(),
            github_app_id=env.get("GITHUB_APP_ID") or None,
            github_test_repository=env.get("GITHUB_TEST_REPOSITORY") or None,
            github_app_private_key=env.get("GITHUB_APP_PRIVATE_KEY") or None,
            github_webhook_secret=env.get("GITHUB_WEBHOOK_SECRET") or None,
            tiger_database_url=env.get("TIGER_DATABASE_URL") or None,
            redis_url=env.get("REDIS_URL") or None,
            model_api_key=env.get("MODEL_API_KEY") or None,
        )

    def public_summary(self) -> dict[str, str | bool]:
        """Return log-safe settings without exposing credentials or connection URLs."""
        return {
            "app_name": self.app_name,
            "environment": self.environment,
            "log_level": self.log_level,
            "github_configured": bool(self.github_app_id and self.github_app_private_key and self.github_webhook_secret),
            "tiger_configured": bool(self.tiger_database_url),
            "redis_configured": bool(self.redis_url),
            "model_configured": bool(self.model_api_key),
        }
