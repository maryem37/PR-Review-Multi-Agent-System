from datetime import datetime, timezone
import json
from pathlib import Path

import pytest
from fastapi import HTTPException

from backend.app.approvals import (
    ApprovalAlreadyDecided,
    ApprovalNotFound,
    InMemoryApprovalRepository,
    PgApprovalRepository,
    require_approval_token,
)


def test_only_low_confidence_or_critical_reviews_are_queued() -> None:
    repository = InMemoryApprovalRepository()
    args = {
        "review_id": "review-1",
        "repository": "owner/repo",
        "pull_request_number": 9,
        "findings": [],
    }

    assert repository.enqueue_review(**args, global_confidence=0.6) is None
    low = repository.enqueue_review(**args, global_confidence=0.59)
    critical = repository.enqueue_review(
        **{**args, "review_id": "review-2", "findings": [{"severity": "CRITICAL"}]},
        global_confidence=0.99,
    )

    assert low is not None and low.status == "pending"
    assert critical is not None and critical.status == "pending"


def test_in_memory_decision_records_actor_time_reason_and_audit_link_once() -> None:
    repository = InMemoryApprovalRepository()
    queued = repository.enqueue_review(
        review_id="review-1",
        repository="owner/repo",
        pull_request_number=9,
        findings=[{"severity": "MAJOR", "category": "logic"}],
        global_confidence=0.2,
    )
    assert queued is not None

    decided = repository.decide(
        review_id="review-1", decision="approved", actor="  Maryem ", reason="  checked  "
    )

    assert decided.status == "approved"
    assert decided.actor == "Maryem"
    assert decided.reason == "checked"
    assert decided.decided_at is not None and decided.decided_at.tzinfo == timezone.utc
    assert decided.audit_event_ids == (1, 2)
    with pytest.raises(ApprovalAlreadyDecided):
        repository.decide(
            review_id="review-1", decision="rejected", actor="Maryem", reason="change"
        )
    with pytest.raises(ApprovalNotFound):
        repository.decide(review_id="missing", decision="approved", actor="Maryem", reason="ok")


def test_in_memory_queue_is_idempotent_and_reason_is_required() -> None:
    repository = InMemoryApprovalRepository()
    request = {
        "review_id": "review-1",
        "repository": "owner/repo",
        "pull_request_number": 9,
        "findings": [],
        "global_confidence": 0.1,
    }
    first = repository.enqueue_review(**request)
    second = repository.enqueue_review(**request)
    assert first is second
    assert first is not None and first.audit_event_ids == (1,)
    with pytest.raises(ValueError, match="reason"):
        repository.decide(
            review_id="review-1", decision="rejected", actor="Maryem", reason="  "
        )


class FakeCursor:
    def __init__(self, *, existing_row=None) -> None:
        self.existing_row = existing_row
        self.current_row = None
        self.rowcount = 0
        self.statements: list[tuple[str, tuple | None]] = []

    def execute(self, statement, parameters=None) -> None:
        self.statements.append((" ".join(statement.split()), parameters))
        normalized = " ".join(statement.split()).upper()
        if "SELECT CREATED_AT FROM APPROVAL_REQUESTS" in normalized:
            self.current_row = (datetime(2026, 12, 14, tzinfo=timezone.utc),)
        elif "FROM APPROVAL_REQUESTS AS R" in normalized:
            self.current_row = self.existing_row
        elif "FROM APPROVAL_REQUESTS WHERE REVIEW_ID" in normalized:
            self.current_row = self.existing_row
        elif "INSERT INTO AGENT_EVENTS" in normalized:
            self.current_row = (datetime(2026, 12, 14, tzinfo=timezone.utc), 77)
        elif normalized.startswith("UPDATE APPROVAL_REQUESTS"):
            self.rowcount = 1
            self.current_row = None
        else:
            self.current_row = None

    def fetchone(self):
        row, self.current_row = self.current_row, None
        return row

    def fetchall(self):
        return []

    def close(self) -> None:
        pass


class FakeConnection:
    def __init__(self, cursor: FakeCursor) -> None:
        self.fake_cursor = cursor
        self.commits = 0
        self.rollbacks = 0
        self.closed = False

    def cursor(self) -> FakeCursor:
        return self.fake_cursor

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def close(self) -> None:
        self.closed = True


def test_postgres_repository_appends_queue_event_and_uses_simulated_connection() -> None:
    cursor = FakeCursor()
    connection = FakeConnection(cursor)
    repository = PgApprovalRepository(connection_factory=lambda: connection)

    result = repository.enqueue_review(
        review_id="review-1",
        repository="owner/repo",
        pull_request_number=9,
        findings=[{"severity": "CRITICAL"}],
        global_confidence=0.9,
    )

    assert result is not None and result.audit_event_ids == (77,)
    assert connection.commits == 1 and connection.rollbacks == 0 and connection.closed
    statements = [statement.upper() for statement, _ in cursor.statements]
    assert any(statement.startswith("INSERT INTO AGENT_EVENTS") for statement in statements)
    assert any(statement.startswith("INSERT INTO APPROVAL_REQUESTS") for statement in statements)
    assert not any("UPDATE AGENT_EVENTS" in statement for statement in statements)


def test_postgres_decision_uses_simulated_transaction_and_links_append_only_event() -> None:
    created_at = datetime(2026, 12, 14, tzinfo=timezone.utc)
    existing = (
        "review-1",
        "owner/repo",
        9,
        json.dumps([{"severity": "MAJOR"}]),
        0.2,
        "pending",
        created_at,
        31,
    )
    cursor = FakeCursor(existing_row=existing)
    connection = FakeConnection(cursor)
    repository = PgApprovalRepository(connection_factory=lambda: connection)

    result = repository.decide(
        review_id="review-1", decision="rejected", actor="reviewer", reason="needs changes"
    )

    assert result.status == "rejected"
    assert result.audit_event_ids == (31, 77)
    assert result.actor == "reviewer" and result.reason == "needs changes"
    assert connection.commits == 1 and connection.rollbacks == 0 and connection.closed
    statements = [statement.upper() for statement, _ in cursor.statements]
    assert any("FOR UPDATE" in statement for statement in statements)
    assert any(statement.startswith("INSERT INTO APPROVAL_DECISIONS") for statement in statements)
    assert any(statement.startswith("UPDATE APPROVAL_REQUESTS") for statement in statements)
    assert not any("UPDATE AGENT_EVENTS" in statement for statement in statements)


def test_postgres_repository_rejects_a_second_decision() -> None:
    existing = (
        "review-1",
        "owner/repo",
        9,
        json.dumps([]),
        0.2,
        "approved",
        datetime(2026, 12, 14, tzinfo=timezone.utc),
        31,
    )
    cursor = FakeCursor(existing_row=existing)
    connection = FakeConnection(cursor)
    repository = PgApprovalRepository(connection_factory=lambda: connection)

    with pytest.raises(ApprovalAlreadyDecided):
        repository.decide(
            review_id="review-1", decision="rejected", actor="reviewer", reason="again"
        )

    assert connection.rollbacks == 1
    assert not any("INSERT INTO AGENT_EVENTS" in statement.upper() for statement, _ in cursor.statements)


def test_fastapi_mounts_approval_queue_and_decision_routes() -> None:
    from backend.app.main import app

    paths = app.openapi()["paths"]
    assert "get" in paths["/api/approvals"]
    assert "post" in paths["/api/approvals"]
    assert "post" in paths["/api/approvals/{review_id}/decision"]


def test_api_token_is_required_and_compared(monkeypatch) -> None:
    monkeypatch.setenv("APPROVALS_API_TOKEN", "secret-test-token")
    assert require_approval_token("Bearer secret-test-token") is None
    with pytest.raises(HTTPException) as unauthorized:
        require_approval_token("Bearer wrong")
    assert unauthorized.value.status_code == 401
    monkeypatch.setenv("APPROVALS_API_TOKEN", "")
    with pytest.raises(HTTPException) as unavailable:
        require_approval_token("Bearer secret-test-token")
    assert unavailable.value.status_code == 503


def test_migration_is_idempotent_and_links_both_audit_events() -> None:
    migration = (Path(__file__).parents[2] / "migrations" / "002_approvals.sql").read_text()
    normalized = " ".join(migration.lower().split())

    assert "create table if not exists approval_requests" in normalized
    assert "create table if not exists approval_decisions" in normalized
    assert "references agent_events (review_id, occurred_at, event_id)" in normalized
    assert "create unique index if not exists agent_events_review_time_event_key" in normalized
    assert "insert into agent_events" not in normalized
    assert "update agent_events" not in normalized
    assert "delete from agent_events" not in normalized
