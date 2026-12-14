"""Real Tiger Cloud integration coverage for hybrid retrieval and audit retention."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import os
from uuid import uuid4

import pytest

from backend.app.events.repository import append_event, monthly_cost
from backend.app.memory.database import connect_tiger, safe_database_diagnostic
from backend.app.memory.repository import search_code_chunks, upsert_code_chunk
from backend.app.memory.schema import apply_memory_schema, quote_schema
from backend.app.memory.embeddings import VECTOR_DIMENSIONS


class DeterministicFakeEmbedder:
    """Stable 256-dimensional fixture; production embedding provider remains injectable."""

    def embed(self, text: str) -> list[float]:
        value = sum(text.encode("utf-8")) % 251
        return [((value + index) % 251) / 251 for index in range(VECTOR_DIMENSIONS)]


def test_fake_embedder_is_deterministic_and_256_dimensional() -> None:
    embedder = DeterministicFakeEmbedder()
    first = embedder.embed("fixed test input")
    assert len(first) == VECTOR_DIMENSIONS == 256
    assert first == embedder.embed("fixed test input")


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


def _execute_autocommit(connection, cursor, statement: str, parameters: tuple) -> None:
    connection.commit()
    previous_autocommit = connection.autocommit
    connection.autocommit = True
    try:
        cursor.execute(statement, parameters)
    finally:
        connection.autocommit = previous_autocommit


def test_execute_autocommit_restores_mode_after_success() -> None:
    class Connection:
        autocommit = False

        def commit(self) -> None:
            pass

    class Cursor:
        def __init__(self, connection) -> None:
            self.connection = connection

        def execute(self, statement, parameters) -> None:
            assert self.connection.autocommit is True

    connection = Connection()
    _execute_autocommit(connection, Cursor(connection), "CALL test()", ())

    assert connection.autocommit is False


def test_execute_autocommit_restores_mode_after_error() -> None:
    class Connection:
        autocommit = False

        def commit(self) -> None:
            pass

    class Cursor:
        def __init__(self, connection) -> None:
            self.connection = connection

        def execute(self, statement, parameters) -> None:
            assert self.connection.autocommit is True
            raise RuntimeError("simulated SQL failure")

    connection = Connection()
    with pytest.raises(RuntimeError, match="simulated SQL failure"):
        _execute_autocommit(connection, Cursor(connection), "CALL test()", ())

    assert connection.autocommit is False


def _refresh_month(connection, schema: str, start: datetime, end: datetime) -> None:
    cursor = connection.cursor()
    try:
        _execute_autocommit(
            connection,
            cursor,
            "CALL refresh_continuous_aggregate(%s::regclass, %s::timestamptz, %s::timestamptz)",
            (f"{schema}.agent_event_cost_monthly", start, end),
        )
    finally:
        cursor.close()


def _run_retention_job(connection, schema: str, *, table: str) -> None:
    cursor = connection.cursor()
    try:
        if table == "agent_events":
            cursor.execute(
                """SELECT job_id FROM timescaledb_information.jobs
                   WHERE hypertable_schema = %s AND hypertable_name = 'agent_events'
                     AND proc_name = 'policy_retention'""",
                (schema,),
            )
        else:
            cursor.execute(
                """SELECT job_id FROM timescaledb_information.jobs
                   WHERE proc_schema = %s AND proc_name = 'purge_expired_code_chunks'""",
                (schema,),
            )
        rows = cursor.fetchall()
        if len(rows) != 1:
            raise AssertionError("Expected one scheduled retention job.")
        _execute_autocommit(connection, cursor, "CALL run_job(%s::integer)", (rows[0][0],))
    finally:
        cursor.close()


def _drop_test_schema(connection, schema: str) -> None:
    cursor = connection.cursor()
    try:
        connection.rollback()
        cursor.execute(
            """SELECT job_id FROM timescaledb_information.jobs
               WHERE proc_schema = %s OR hypertable_schema = %s""",
            (schema, schema),
        )
        for row in cursor.fetchall():
            cursor.execute("SELECT delete_job(%s::integer)", (row[0],))
        connection.commit()
        cursor.execute(f"DROP SCHEMA IF EXISTS {quote_schema(schema)} CASCADE")
        connection.commit()
    except Exception:
        connection.rollback()
        try:
            cursor.execute(f"DROP SCHEMA IF EXISTS {quote_schema(schema)} CASCADE")
            connection.commit()
        except Exception:
            connection.rollback()
            raise RuntimeError("Tiger Cloud test schema cleanup failed.") from None
    finally:
        cursor.close()


def test_hybrid_memory_cost_events_and_retention_on_tiger() -> None:
    if not os.environ.get("TIGER_DATABASE_URL"):
        pytest.fail("Set TIGER_DATABASE_URL in the process environment to run this integration test.")

    schema = f"test_memory_{uuid4().hex}"
    try:
        connection = connect_tiger()
    except Exception as error:
        pytest.fail(f"Tiger Cloud connection failed ({safe_database_diagnostic(error)}).")

    try:
        cursor = connection.cursor()
        try:
            cursor.execute(f"CREATE SCHEMA {quote_schema(schema)}")
            cursor.execute(f"SET search_path TO {quote_schema(schema)}, public")
        finally:
            cursor.close()

        apply_memory_schema(connection, schema)
        apply_memory_schema(connection, schema)

        embedder = DeterministicFakeEmbedder()
        now = datetime.now(timezone.utc)
        chunk_id = upsert_code_chunk(
            connection,
            embedder,
            repository="test/repository",
            source_revision="test-revision",
            path="src/auth.py",
            chunk_index=0,
            content="validate signed webhook delivery before queueing",
        )
        results = search_code_chunks(
            connection,
            embedder,
            repository="test/repository",
            source_revision="test-revision",
            query="signed webhook delivery",
            limit=3,
        )
        assert results and results[0]["chunk_id"] == chunk_id
        assert results[0]["path"] == "src/auth.py"

        append_event(
            connection,
            repository="test/repository",
            review_id="test-review",
            pull_request_number=1,
            event_type="agent.completed",
            agent_type="quality",
            provider="test-provider",
            model="fake",
            input_tokens=100,
            output_tokens=20,
            cost_usd=Decimal("0.10"),
            occurred_at=now - timedelta(days=1),
        )
        append_event(
            connection,
            repository="test/repository",
            review_id="test-review",
            pull_request_number=1,
            event_type="review.completed",
            provider="test-provider",
            model="fake",
            cost_usd=Decimal("0.25"),
            occurred_at=now - timedelta(days=2),
        )

        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        if month_start.month == 12:
            next_month = month_start.replace(year=month_start.year + 1, month=1)
        else:
            next_month = month_start.replace(month=month_start.month + 1)
        _refresh_month(connection, schema, month_start, next_month)
        assert monthly_cost(
            connection, repository="test/repository", month_start=month_start
        ) == Decimal("0.350000")
        assert monthly_cost(
            connection, repository="test/repository", month_start=month_start
        ) <= Decimal("10.00")

        connection.commit()
        cursor = connection.cursor()
        try:
            cursor.execute("SAVEPOINT append_only_probe")
            try:
                cursor.execute(
                    "UPDATE agent_events SET cost_usd = 0 WHERE review_id = %s",
                    ("test-review",),
                )
            except Exception:
                cursor.execute("ROLLBACK TO SAVEPOINT append_only_probe")
                cursor.execute("RELEASE SAVEPOINT append_only_probe")
            else:
                cursor.execute("RELEASE SAVEPOINT append_only_probe")
                pytest.fail("agent_events accepted an UPDATE despite its append-only contract.")
        finally:
            cursor.close()

        cursor = connection.cursor()
        try:
            cursor.execute("SAVEPOINT append_only_truncate_probe")
            try:
                cursor.execute("TRUNCATE agent_events")
            except Exception as error:
                details = error.args[0] if error.args else None
                message = details.get("M") if isinstance(details, dict) else None
                cursor.execute("ROLLBACK TO SAVEPOINT append_only_truncate_probe")
                cursor.execute("RELEASE SAVEPOINT append_only_truncate_probe")
                assert message == "agent_events is append-only", (
                    "TRUNCATE failed for a reason other than the append-only trigger."
                )
            else:
                cursor.execute("RELEASE SAVEPOINT append_only_truncate_probe")
                pytest.fail("agent_events accepted TRUNCATE despite its append-only contract.")
        finally:
            cursor.close()

        stale = now - timedelta(days=31)
        stale_chunk_id = upsert_code_chunk(
            connection,
            embedder,
            repository="test/repository",
            source_revision="old-revision",
            path="old.py",
            chunk_index=0,
            content="expired chunk",
            indexed_at=stale,
        )
        append_event(
            connection,
            repository="test/repository",
            review_id="expired-review",
            pull_request_number=1,
            event_type="expired.test",
            occurred_at=stale,
        )
        _run_retention_job(connection, schema, table="agent_events")
        _run_retention_job(connection, schema, table="code_chunks")

        cursor = connection.cursor()
        try:
            cursor.execute("SELECT 1 FROM code_chunks WHERE chunk_id = %s", (stale_chunk_id,))
            assert cursor.fetchone() is None
            cursor.execute("SELECT 1 FROM agent_events WHERE review_id = %s", ("expired-review",))
            assert cursor.fetchone() is None
            cursor.execute(
                "SELECT 1 FROM agent_events WHERE review_id = %s AND repository = %s",
                ("test-review", "test/repository"),
            )
            linked_events = cursor.fetchall()
            assert len(linked_events) == 2
            cursor.execute(
                """SELECT DISTINCT repository, pull_request_number
                   FROM agent_events WHERE review_id = %s""",
                ("test-review",),
            )
            linked_repository = cursor.fetchone()
            assert linked_repository is not None
            assert tuple(linked_repository) == ("test/repository", 1)
        finally:
            cursor.close()
    except AssertionError:
        raise
    except Exception as error:
        pytest.fail(f"Tiger Cloud memory integration failed ({safe_database_diagnostic(error)}).")
    finally:
        try:
            _drop_test_schema(connection, schema)
        finally:
            try:
                connection.close()
            except Exception:
                pass
