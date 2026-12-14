"""Human approval queue, PostgreSQL storage, and API routes."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
import hmac
import json
import os
from threading import RLock
from typing import Any, Callable, Literal, Protocol

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, field_validator

from backend.app.memory.database import connect_tiger


LOW_CONFIDENCE_THRESHOLD = 0.6
Decision = Literal["approved", "rejected"]


class ApprovalError(Exception):
    """Base error for approval repository operations."""


class ApprovalNotFound(ApprovalError):
    pass


class ApprovalAlreadyDecided(ApprovalError):
    pass


class ApprovalStoreError(ApprovalError):
    pass


@dataclass(frozen=True)
class ApprovalRequest:
    review_id: str
    repository: str
    pull_request_number: int
    findings: tuple[dict[str, Any], ...]
    global_confidence: float
    status: str
    created_at: datetime
    audit_event_ids: tuple[int, ...] = ()
    decision: str | None = None
    actor: str | None = None
    decided_at: datetime | None = None
    reason: str | None = None


class ApprovalRepository(Protocol):
    def enqueue_review(
        self,
        *,
        review_id: str,
        repository: str,
        pull_request_number: int,
        findings: list[dict[str, Any]],
        global_confidence: float,
    ) -> ApprovalRequest | None: ...

    def list_pending(self) -> list[ApprovalRequest]: ...

    def decide(
        self, *, review_id: str, decision: Decision, actor: str, reason: str
    ) -> ApprovalRequest: ...


def _requires_approval(findings: list[dict[str, Any]], confidence: float) -> bool:
    if not 0.0 <= confidence <= 1.0:
        raise ValueError("Global confidence must be between 0 and 1.")
    return confidence < LOW_CONFIDENCE_THRESHOLD or any(
        str(finding.get("severity", "")).upper() == "CRITICAL" for finding in findings
    )


def _validated_decision_fields(actor: str, reason: str) -> tuple[str, str]:
    actor = actor.strip()
    reason = reason.strip()
    if not actor:
        raise ValueError("An actor is required.")
    if not reason:
        raise ValueError("A decision reason is required.")
    return actor, reason


class InMemoryApprovalRepository:
    """Thread-safe test repository; records approval actions as linked audit events."""

    def __init__(self) -> None:
        self._requests: dict[str, ApprovalRequest] = {}
        self._next_event_id = 1
        self._lock = RLock()

    def enqueue_review(
        self,
        *,
        review_id: str,
        repository: str,
        pull_request_number: int,
        findings: list[dict[str, Any]],
        global_confidence: float,
    ) -> ApprovalRequest | None:
        if not _requires_approval(findings, global_confidence):
            return None
        with self._lock:
            existing = self._requests.get(review_id)
            if existing is not None:
                return existing
            now = datetime.now(timezone.utc)
            event_id = self._next_event_id
            self._next_event_id += 1
            request = ApprovalRequest(
                review_id=review_id,
                repository=repository,
                pull_request_number=pull_request_number,
                findings=tuple(dict(finding) for finding in findings),
                global_confidence=global_confidence,
                status="pending",
                created_at=now,
                audit_event_ids=(event_id,),
            )
            self._requests[review_id] = request
            return request

    def list_pending(self) -> list[ApprovalRequest]:
        with self._lock:
            return sorted(
                (item for item in self._requests.values() if item.status == "pending"),
                key=lambda item: (item.created_at, item.review_id),
            )

    def decide(
        self, *, review_id: str, decision: Decision, actor: str, reason: str
    ) -> ApprovalRequest:
        actor, reason = _validated_decision_fields(actor, reason)
        if decision not in ("approved", "rejected"):
            raise ValueError("Decision must be approved or rejected.")
        with self._lock:
            current = self._requests.get(review_id)
            if current is None:
                raise ApprovalNotFound("Approval request not found.")
            if current.status != "pending":
                raise ApprovalAlreadyDecided("Approval request already has a decision.")
            event_id = self._next_event_id
            self._next_event_id += 1
            decided = replace(
                current,
                status=decision,
                decision=decision,
                actor=actor,
                decided_at=datetime.now(timezone.utc),
                reason=reason,
                audit_event_ids=(*current.audit_event_ids, event_id),
            )
            self._requests[review_id] = decided
            return decided


class PgApprovalRepository:
    """pg8000-backed repository. Connection factory injection keeps tests offline."""

    def __init__(self, connection_factory: Callable[[], Any] = connect_tiger) -> None:
        self._connection_factory = connection_factory

    @staticmethod
    def _request_from_row(row: Any) -> ApprovalRequest:
        findings = row[3]
        if isinstance(findings, str):
            findings = json.loads(findings)
        event_ids = tuple(event_id for event_id in (row[7], row[12]) if event_id is not None)
        return ApprovalRequest(
            review_id=row[0],
            repository=row[1],
            pull_request_number=int(row[2]),
            findings=tuple(dict(item) for item in findings),
            global_confidence=float(row[4]),
            status=row[5],
            created_at=row[6],
            audit_event_ids=event_ids,
            decision=row[8],
            actor=row[9],
            decided_at=row[10],
            reason=row[11],
        )

    @staticmethod
    def _load_request(cursor: Any, review_id: str) -> ApprovalRequest | None:
        cursor.execute(
            """SELECT r.review_id, r.repository, r.pull_request_number, r.findings,
                      r.global_confidence, r.status, r.created_at, r.queue_event_id,
                      d.decision, d.actor, d.decided_at, d.reason, d.audit_event_id
               FROM approval_requests AS r
               LEFT JOIN approval_decisions AS d USING (review_id)
               WHERE r.review_id = %s""",
            (review_id,),
        )
        row = cursor.fetchone()
        return PgApprovalRepository._request_from_row(row) if row is not None else None

    def enqueue_review(
        self,
        *,
        review_id: str,
        repository: str,
        pull_request_number: int,
        findings: list[dict[str, Any]],
        global_confidence: float,
    ) -> ApprovalRequest | None:
        if not _requires_approval(findings, global_confidence):
            return None
        connection = self._connection_factory()
        cursor = connection.cursor()
        try:
            cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s::text, 0))",
                (review_id,),
            )
            existing = self._load_request(cursor, review_id)
            if existing is not None:
                connection.commit()
                return existing
            cursor.execute(
                """INSERT INTO agent_events
                       (repository, review_id, pull_request_number, event_type)
                   VALUES (%s, %s, %s, 'approval.queued')
                   RETURNING occurred_at, event_id""",
                (repository, review_id, pull_request_number),
            )
            event_at, event_id = cursor.fetchone()
            cursor.execute(
                """INSERT INTO approval_requests
                       (review_id, repository, pull_request_number, findings,
                        global_confidence, status, queue_event_at, queue_event_id)
                   VALUES (%s, %s, %s, %s::jsonb, %s, 'pending', %s::timestamptz, %s)""",
                (
                    review_id,
                    repository,
                    pull_request_number,
                    json.dumps(findings, separators=(",", ":")),
                    global_confidence,
                    event_at,
                    event_id,
                ),
            )
            cursor.execute("SELECT created_at FROM approval_requests WHERE review_id = %s", (review_id,))
            created_at = cursor.fetchone()[0]
            connection.commit()
            return ApprovalRequest(
                review_id=review_id,
                repository=repository,
                pull_request_number=pull_request_number,
                findings=tuple(dict(item) for item in findings),
                global_confidence=global_confidence,
                status="pending",
                created_at=created_at,
                audit_event_ids=(int(event_id),),
            )
        except ApprovalError:
            connection.rollback()
            raise
        except Exception:
            connection.rollback()
            raise ApprovalStoreError("Approval storage operation failed.") from None
        finally:
            cursor.close()
            connection.close()

    def list_pending(self) -> list[ApprovalRequest]:
        connection = self._connection_factory()
        cursor = connection.cursor()
        try:
            cursor.execute(
                """SELECT r.review_id, r.repository, r.pull_request_number, r.findings,
                          r.global_confidence, r.status, r.created_at, r.queue_event_id,
                          d.decision, d.actor, d.decided_at, d.reason, d.audit_event_id
                   FROM approval_requests AS r
                   LEFT JOIN approval_decisions AS d USING (review_id)
                   WHERE r.status = 'pending'
                   ORDER BY r.created_at, r.review_id"""
            )
            return [self._request_from_row(row) for row in cursor.fetchall()]
        except Exception:
            raise ApprovalStoreError("Approval storage operation failed.") from None
        finally:
            cursor.close()
            connection.close()

    def decide(
        self, *, review_id: str, decision: Decision, actor: str, reason: str
    ) -> ApprovalRequest:
        actor, reason = _validated_decision_fields(actor, reason)
        if decision not in ("approved", "rejected"):
            raise ValueError("Decision must be approved or rejected.")
        connection = self._connection_factory()
        cursor = connection.cursor()
        try:
            cursor.execute(
                """SELECT review_id, repository, pull_request_number, findings,
                          global_confidence, status, created_at, queue_event_id
                   FROM approval_requests WHERE review_id = %s FOR UPDATE""",
                (review_id,),
            )
            row = cursor.fetchone()
            if row is None:
                raise ApprovalNotFound("Approval request not found.")
            if row[5] != "pending":
                raise ApprovalAlreadyDecided("Approval request already has a decision.")
            cursor.execute(
                """INSERT INTO agent_events
                       (repository, review_id, pull_request_number, event_type)
                   VALUES (%s, %s, %s, %s)
                   RETURNING occurred_at, event_id""",
                (row[1], review_id, int(row[2]), f"approval.{decision}"),
            )
            event_at, event_id = cursor.fetchone()
            cursor.execute(
                """INSERT INTO approval_decisions
                       (review_id, decision, actor, decided_at, reason,
                        audit_event_at, audit_event_id)
                   VALUES (%s, %s, %s, %s::timestamptz, %s, %s::timestamptz, %s)""",
                (review_id, decision, actor, event_at, reason, event_at, event_id),
            )
            cursor.execute(
                "UPDATE approval_requests SET status = %s WHERE review_id = %s AND status = 'pending'",
                (decision, review_id),
            )
            if cursor.rowcount != 1:
                raise ApprovalAlreadyDecided("Approval request already has a decision.")
            connection.commit()
            return ApprovalRequest(
                review_id=review_id,
                repository=row[1],
                pull_request_number=int(row[2]),
                findings=tuple(dict(item) for item in (json.loads(row[3]) if isinstance(row[3], str) else row[3])),
                global_confidence=float(row[4]),
                status=decision,
                created_at=row[6],
                audit_event_ids=(int(row[7]), int(event_id)),
                decision=decision,
                actor=actor,
                decided_at=event_at,
                reason=reason,
            )
        except ApprovalError:
            connection.rollback()
            raise
        except Exception:
            connection.rollback()
            raise ApprovalStoreError("Approval storage operation failed.") from None
        finally:
            cursor.close()
            connection.close()


def require_approval_token(
    authorization: str | None = Header(default=None),
) -> None:
    expected = os.environ.get("APPROVALS_API_TOKEN", "")
    if not expected.strip():
        raise HTTPException(status_code=503, detail="Approval API authentication is unavailable.")
    scheme, separator, supplied = (authorization or "").partition(" ")
    if not separator or scheme.lower() != "bearer" or not hmac.compare_digest(
        supplied.encode("utf-8"), expected.encode("utf-8")
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid approval API credentials.",
            headers={"WWW-Authenticate": "Bearer"},
        )


def get_approval_repository(request: Request) -> ApprovalRepository:
    repository = getattr(request.app.state, "approval_repository", None)
    return repository if repository is not None else PgApprovalRepository()


class DecisionInput(BaseModel):
    decision: Decision
    actor: str
    reason: str

    @field_validator("actor", "reason")
    @classmethod
    def non_empty_trimmed(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Actor and decision reason are required.")
        return value


class ReviewInput(BaseModel):
    review_id: str
    repository: str
    pull_request_number: int
    findings: list[dict[str, Any]]
    global_confidence: float


router = APIRouter(prefix="/api/approvals", tags=["approvals"])


@router.post("", dependencies=[Depends(require_approval_token)])
def enqueue_approval(
    body: ReviewInput,
    repository: ApprovalRepository = Depends(get_approval_repository),
) -> dict[str, Any]:
    try:
        request = repository.enqueue_review(
            review_id=body.review_id,
            repository=body.repository,
            pull_request_number=body.pull_request_number,
            findings=body.findings,
            global_confidence=body.global_confidence,
        )
        return {"queued": request is not None, "approval": asdict(request) if request else None}
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    except ApprovalStoreError:
        raise HTTPException(status_code=503, detail="Approval storage is unavailable.") from None


@router.get("", dependencies=[Depends(require_approval_token)])
def list_approvals(
    repository: ApprovalRepository = Depends(get_approval_repository),
) -> list[dict[str, Any]]:
    try:
        return [asdict(item) for item in repository.list_pending()]
    except ApprovalStoreError:
        raise HTTPException(status_code=503, detail="Approval storage is unavailable.") from None


@router.post("/{review_id}/decision", dependencies=[Depends(require_approval_token)])
def decide_approval(
    review_id: str,
    body: DecisionInput,
    repository: ApprovalRepository = Depends(get_approval_repository),
) -> dict[str, Any]:
    try:
        request = repository.decide(
            review_id=review_id,
            decision=body.decision,
            actor=body.actor,
            reason=body.reason,
        )
        return asdict(request)
    except ApprovalNotFound:
        raise HTTPException(status_code=404, detail="Approval request not found.") from None
    except ApprovalAlreadyDecided:
        raise HTTPException(status_code=409, detail="Approval request already has a decision.") from None
    except ApprovalStoreError:
        raise HTTPException(status_code=503, detail="Approval storage is unavailable.") from None
