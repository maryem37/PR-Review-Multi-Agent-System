from backend.app.config import Settings


def test_defaults_use_environment_safe_values(empty_environment: dict[str, str]) -> None:
    settings = Settings.from_env(empty_environment)

    assert settings.app_name == "PR Review Agent"
    assert settings.environment == "development"
    assert settings.log_level == "INFO"
    assert settings.public_summary()["github_configured"] is False


def test_settings_read_credentials_from_environment() -> None:
    settings = Settings.from_env(
        {
            "APP_ENV": "test",
            "LOG_LEVEL": "debug",
            "GITHUB_APP_ID": "42",
            "GITHUB_APP_PRIVATE_KEY": "private-key-marker",
            "GITHUB_WEBHOOK_SECRET": "webhook-secret-marker",
            "TIGER_DATABASE_URL": "postgres://user:password@host/db",
            "REDIS_URL": "redis://user:password@host/0",
            "MODEL_API_KEY": "model-key-marker",
        }
    )

    assert settings.environment == "test"
    assert settings.log_level == "DEBUG"
    assert settings.github_app_private_key == "private-key-marker"
    assert settings.public_summary()["github_configured"] is True
    assert settings.public_summary()["tiger_configured"] is True
    assert settings.public_summary()["redis_configured"] is True
    assert settings.public_summary()["model_configured"] is True


def test_repr_and_public_summary_never_include_secret_values() -> None:
    markers = [
        "private-key-marker",
        "webhook-secret-marker",
        "postgres://user:password@host/db",
        "redis://user:password@host/0",
        "model-key-marker",
    ]
    settings = Settings.from_env(
        {
            "GITHUB_APP_ID": "42",
            "GITHUB_APP_PRIVATE_KEY": markers[0],
            "GITHUB_WEBHOOK_SECRET": markers[1],
            "TIGER_DATABASE_URL": markers[2],
            "REDIS_URL": markers[3],
            "MODEL_API_KEY": markers[4],
        }
    )
    rendered = repr(settings) + repr(settings.public_summary())

    assert all(marker not in rendered for marker in markers)
