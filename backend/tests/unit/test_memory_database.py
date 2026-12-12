from backend.app.memory.database import safe_database_diagnostic


def test_safe_database_diagnostic_includes_category_and_sqlstate_only() -> None:
    # pg8000 stores PostgreSQL protocol fields in args[0], with C as SQLSTATE.
    error = Exception(
        {"C": "42P18", "M": "could not translate host name db.example.com token=secret"}
    )

    diagnostic = safe_database_diagnostic(error)

    assert diagnostic == "host, SQLSTATE 42P18"
    assert "db.example.com" not in diagnostic
    assert "secret" not in diagnostic


def test_safe_database_diagnostic_redacts_unrecognized_sqlstate() -> None:
    error = Exception({"C": "sensitive-data", "M": "details"})

    assert safe_database_diagnostic(error) == "other, SQLSTATE unknown"
