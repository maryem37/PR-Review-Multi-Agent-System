from pathlib import Path
import json
import logging
import socket
import ssl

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


def result_json(output: str) -> dict[str, object]:
    return json.loads(output)


def test_missing_credentials_are_reported_by_name_only(capsys) -> None:
    result = checker.check_provider_secrets({"TIGER_DATABASE_URL": "must-not-print"})

    output = capsys.readouterr()
    assert result == 1
    assert "REDIS_URL" in output.err
    assert "must-not-print" not in output.err


def test_success_checks_tiger_extensions_and_redis_without_printing_values(
    monkeypatch, capsys
) -> None:
    environment = configured_environment()
    checked: list[str] = []
    monkeypatch.setattr(
        checker,
        "_check_tiger_cloud",
        lambda _url: (checker.REQUIRED_EXTENSIONS, None),
    )
    monkeypatch.setattr(checker, "_check_redis_sync", lambda _url: checked.append("redis"))

    result = checker.check_provider_secrets(environment)

    output = capsys.readouterr()
    receipt = result_json(output.out)
    assert result == 0
    assert checked == ["redis"]
    assert receipt["checks"]["tiger_cloud"] == {"status": "passed"}
    assert receipt["checks"]["redis"] == {"status": "passed"}
    assert receipt["checks"]["extensions"]["status"] == "passed"
    for value in environment.values():
        assert value not in output.out + output.err


def test_tiger_uses_pg8000_with_tls_and_checks_extensions(monkeypatch) -> None:
    class FakeCursor:
        description = None

        def __init__(self) -> None:
            self.queries: list[str] = []

        def execute(self, query: str) -> None:
            self.queries.append(query)

        def fetchone(self) -> tuple[int]:
            return (1,)

        def fetchall(self) -> list[tuple[str]]:
            return [(name,) for name in checker.REQUIRED_EXTENSIONS]

        def close(self) -> None:
            pass

    class FakeConnection:
        def __init__(self) -> None:
            self.fake_cursor = FakeCursor()
            self.closed = False

        def cursor(self) -> FakeCursor:
            return self.fake_cursor

        def close(self) -> None:
            self.closed = True

    connection = FakeConnection()
    calls: list[dict[str, object]] = []

    def connect(**kwargs: object) -> FakeConnection:
        calls.append(kwargs)
        return connection

    monkeypatch.setattr(checker.pg8000.dbapi, "connect", connect)

    extensions, error = checker._check_tiger_cloud(
        "postgresql://db%40user:p%40ss@db.example:5544/reviews?sslmode=require"
    )

    assert error is None
    assert extensions == tuple(sorted(checker.REQUIRED_EXTENSIONS))
    assert calls[0]["user"] == "db@user"
    assert calls[0]["password"] == "p@ss"
    assert calls[0]["host"] == "db.example"
    assert calls[0]["port"] == 5544
    assert calls[0]["database"] == "reviews"
    assert isinstance(calls[0]["ssl_context"], ssl.SSLContext)
    assert calls[0]["ssl_context"].verify_mode == ssl.CERT_REQUIRED
    assert calls[0]["ssl_context"].check_hostname
    assert calls[0]["ssl_context"].keylog_filename is None
    assert calls[0]["timeout"] == 5
    assert "'vector', 'vectorscale', 'timescaledb'" in connection.fake_cursor.queries[1]
    assert connection.closed


def test_tiger_failure_does_not_skip_redis_and_reports_only_category(
    monkeypatch, capsys
) -> None:
    environment = configured_environment()
    checked: list[str] = []

    def fail_tiger(_url: str) -> None:
        raise socket.gaierror("private-host-fragment.invalid")

    monkeypatch.setattr(checker, "_check_tiger_cloud", fail_tiger)
    monkeypatch.setattr(checker, "_check_redis_sync", lambda _url: checked.append("redis"))

    result = checker.check_provider_secrets(environment)

    output = capsys.readouterr()
    receipt = result_json(output.out)
    assert result == 1
    assert checked == ["redis"]
    assert receipt["checks"]["tiger_cloud"] == {
        "status": "failed",
        "category": "host_not_found",
    }
    assert receipt["checks"]["redis"] == {"status": "passed"}
    assert receipt["checks"]["extensions"]["status"] == "not_checked"
    assert "private-host-fragment" not in output.out + output.err


def test_redis_auth_failure_does_not_expose_exception_text(monkeypatch, capsys) -> None:
    environment = configured_environment()
    monkeypatch.setattr(
        checker,
        "_check_tiger_cloud",
        lambda _url: (checker.REQUIRED_EXTENSIONS, None),
    )

    def fail_redis(_url: str) -> None:
        raise RuntimeError("WRONGPASS private-redis-fragment")

    monkeypatch.setattr(checker, "_check_redis_sync", fail_redis)

    result = checker.check_provider_secrets(environment)

    output = capsys.readouterr()
    receipt = result_json(output.out)
    assert result == 1
    assert receipt["checks"]["redis"] == {
        "status": "failed",
        "category": "authentication",
    }
    assert "private-redis-fragment" not in output.out + output.err


def test_missing_extensions_are_listed_and_fail_the_check(monkeypatch, capsys) -> None:
    environment = configured_environment()
    monkeypatch.setattr(checker, "_check_tiger_cloud", lambda _url: (("vector",), None))
    monkeypatch.setattr(checker, "_check_redis_sync", lambda _url: None)

    result = checker.check_provider_secrets(environment)

    output = capsys.readouterr()
    receipt = result_json(output.out)
    assert result == 1
    assert receipt["checks"]["extensions"]["missing"] == ["timescaledb", "vectorscale"]
    assert receipt["checks"]["redis"] == {"status": "passed"}


def test_extension_query_failure_reports_only_ssl_category(monkeypatch, capsys) -> None:
    environment = configured_environment()
    monkeypatch.setattr(
        checker,
        "_check_tiger_cloud",
        lambda _url: ((), ssl.SSLError("private-certificate-fragment")),
    )
    monkeypatch.setattr(checker, "_check_redis_sync", lambda _url: None)

    result = checker.check_provider_secrets(environment)

    output = capsys.readouterr()
    receipt = result_json(output.out)
    assert result == 1
    assert receipt["checks"]["extensions"] == {
        "status": "failed",
        "category": "ssl",
        "required": list(checker.REQUIRED_EXTENSIONS),
    }
    assert "private-certificate-fragment" not in output.out + output.err


def test_failure_categories_are_restricted_to_safe_labels() -> None:
    errors = (
        (RuntimeError("password authentication failed"), "authentication"),
        (socket.gaierror("name or service not known"), "host_not_found"),
        (TimeoutError("operation timed out"), "timeout"),
        (ssl.SSLError("TLS handshake failed"), "ssl"),
        (RuntimeError("opaque failure"), "other"),
    )

    for error, expected in errors:
        assert checker._failure_category(error) == expected


def test_redis_library_logs_are_suppressed(monkeypatch, capsys) -> None:
    async def fail_with_endpoint_log(_url: str) -> None:
        logging.getLogger("arq.connections").error("endpoint-and-credential-details")
        raise RuntimeError("private-redis-fragment")

    monkeypatch.setattr(checker, "_check_redis", fail_with_endpoint_log)
    try:
        checker._check_redis_sync("rediss://private.example:6379")
    except RuntimeError:
        pass
    else:
        raise AssertionError("expected the fake Redis error")

    output = capsys.readouterr()
    assert "endpoint-and-credential-details" not in output.out + output.err
    assert "private-redis-fragment" not in output.out + output.err


def test_redis_rejects_non_tls_scheme(monkeypatch, capsys) -> None:
    environment = configured_environment()
    environment["REDIS_URL"] = "redis://private.example:6379/0"
    monkeypatch.setattr(
        checker,
        "_check_tiger_cloud",
        lambda _url: (checker.REQUIRED_EXTENSIONS, None),
    )

    result = checker.check_provider_secrets(environment)

    output = capsys.readouterr()
    receipt = result_json(output.out)
    assert result == 1
    assert receipt["checks"]["redis"] == {"status": "failed", "category": "url_scheme"}
    assert "private.example" not in output.out + output.err


def test_environment_example_keeps_every_credential_value_blank() -> None:
    example_path = Path(__file__).resolve().parents[3] / ".env.example"
    lines = example_path.read_text(encoding="utf-8").splitlines()
    values = dict(line.split("=", 1) for line in lines if "=" in line)

    for name in checker.REQUIRED_VARIABLES:
        assert values[name] == ""
