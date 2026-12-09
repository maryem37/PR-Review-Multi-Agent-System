"""ARQ enqueueing with GitHub delivery idempotency."""

from hashlib import sha256
from typing import Any, Protocol


DELIVERY_TTL_SECONDS = 30 * 24 * 60 * 60
_PENDING_TTL_SECONDS = 60
_IDEMPOTENCY_PREFIX = "github:delivery:"
_JOB_PREFIX = "github-delivery-"


class ArqQueue(Protocol):
    async def set(self, name: str, value: str, *, ex: int, nx: bool) -> bool | None: ...

    async def get(self, name: str) -> bytes | str | None: ...

    async def enqueue_job(self, function: str, *args: Any, _job_id: str) -> Any | None: ...


class QueueUnavailable(Exception):
    """The delivery could not be safely queued."""


class QueueBusy(QueueUnavailable):
    """Another request is currently enqueueing this delivery."""


async def enqueue_pull_request(
    queue: ArqQueue,
    delivery_id: str,
    event: dict[str, Any],
) -> bool:
    """Reserve a delivery before enqueueing it; return False for a redelivery."""
    delivery_hash = sha256(delivery_id.encode("utf-8")).hexdigest()
    idempotency_key = f"{_IDEMPOTENCY_PREFIX}{delivery_hash}"
    job_id = f"{_JOB_PREFIX}{delivery_hash}"

    try:
        reserved = await queue.set(
            idempotency_key,
            "pending",
            ex=_PENDING_TTL_SECONDS,
            nx=True,
        )
        if not reserved:
            marker = await queue.get(idempotency_key)
            if marker in (b"pending", "pending"):
                raise QueueBusy
            return False

        # The deterministic ARQ job ID closes the retry window if Redis accepts
        # the job but the client loses the response. Its result is kept for the
        # same period as the durable delivery marker.
        job = await queue.enqueue_job(
            "process_pull_request",
            event,
            _job_id=job_id,
        )
        await queue.set(
            idempotency_key,
            "queued",
            ex=DELIVERY_TTL_SECONDS,
            nx=False,
        )
    except QueueBusy:
        raise
    except Exception:
        # A pending marker expires quickly, allowing GitHub's retry to recover.
        # ARQ's deterministic ID prevents a second job if the first enqueue did
        # succeed but its response was lost.
        raise QueueUnavailable from None

    return job is not None
