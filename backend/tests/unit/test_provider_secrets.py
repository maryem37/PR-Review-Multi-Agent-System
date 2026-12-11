from pathlib import Path
import json

import scripts.check_provider_secrets as checker


def configured_environment() -> dict[str, str]:
    return {
        "TIGER_DATABASE_URL": "postgres://db-user:db-secret@localhost:5432/test?sslmode=require",
        "REDIS_URL": "redis://:redis-secret@localhost:6379/0",
        "MODEL_API_KEY": "model-secret",
        "GITHUB_APP_ID": "12345",
        "GITHUB_APP_PRIVATE_KEY": "github-private-key-secret",
        "GITHUB_WEBHOOK_SECRET": "webhook-secret",
        "GITHUB_TEST_REPOSITORY": "owner/test-repo",
    }


def test_missing_credentials_are_reported_by_name_only(capsys) -> None:
    result = checker.check_provider_secrets({"TIGER_DATABASE_URL": "must-not-print"})

    output = capsys.readouterr()
    assert result == 1
    assert "REDIS_URL" in output.err
    assert "must-not-print" not in output.err


def test_configured_credentials_check_connections_without_printing_values(monkeypatch, capsys) -> None:
    environment = configured_environment()
    checked: list[str] = []
    monkeypatch.setattr(checker, "_check_tiger_cloud", lambda url: checked.append("tiger"))
    monkeypatch.setattr(checker, "_check_redis_sync", lambda url: checked.append("redis"))

    result = checker.check_provider_secrets(environment)

    output = capsys.readouterr()
    assert result == 0
    assert checked == ["tiger", "redis"]
    receipt = json.loads(output.out)
    assert receipt["environment"] == "credentials configured outside the repository in local or hosted secret settings"
    assert receipt["endpoint"] == "Tiger Cloud PostgreSQL and test Redis"
    for value in environment.values():
        assert value not in output.out + output.err


def test_tiger_connection_errors_are_identified_without_exposing_exception_text(
    monkeypatch, capsys
) -> None:
    environment = configured_environment()

    def fail_with_secret(_url: str) -> None:
        raise RuntimeError(environment["TIGER_DATABASE_URL"])

    monkeypatch.setattr(checker, "_check_tiger_cloud", fail_with_secret)

    result = checker.check_provider_secrets(environment)

    output = capsys.readouterr()
    assert result == 1
    assert "Tiger Cloud connectivity check failed" in output.err
    assert environment["TIGER_DATABASE_URL"] not in output.out + output.err


def test_redis_connection_errors_are_identified_without_exposing_exception_text(
    monkeypatch, capsys
) -> None:
    environment = configured_environment()
    monkeypatch.setattr(checker, "_check_tiger_cloud", lambda _url: None)

    def fail_with_secret(_url: str) -> None:
        raise RuntimeError(environment["REDIS_URL"])

    monkeypatch.setattr(checker, "_check_redis_sync", fail_with_secret)

    result = checker.check_provider_secrets(environment)

    output = capsys.readouterr()
    assert result == 1
    assert "Redis connectivity check failed" in output.err
    assert environment["REDIS_URL"] not in output.out + output.err


def test_environment_example_keeps_every_credential_value_blank() -> None:
    example_path = Path(__file__).resolve().parents[3] / ".env.example"
    lines = example_path.read_text(encoding="utf-8").splitlines()
    values = dict(line.split("=", 1) for line in lines if "=" in line)

    for name in checker.REQUIRED_VARIABLES:
        assert values[name] == ""
