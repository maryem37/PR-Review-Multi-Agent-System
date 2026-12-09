import asyncio
import hashlib
import hmac
from collections.abc import Iterator, Sequence

import fakeredis
import httpx
import pytest

from backend.app.main import app


SECRET = "test-webhook-secret"


class FakeArqRedis(fakeredis.FakeAsyncRedis):
    def __init__(self) -> None:
        super().__init__()
        self.jobs: list[dict[str, object]] = []

    async def enqueue_job(self, function: str, *args: object, _job_id: str, **kwargs: object) -> object:
        job = {"function": function, "args": args, "job_id": _job_id, "kwargs": kwargs}
        self.jobs.append(job)
        return job


@pytest.fixture
def webhook_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", SECRET)
    yield


def post_webhooks(
    queue: FakeArqRedis,
    requests: Sequence[tuple[bytes, dict[str, str]]],
) -> list[httpx.Response]:
    async def run() -> list[httpx.Response]:
        async with app.router.lifespan_context(app):
            app.state.arq = queue
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                return [
                    await client.post("/webhooks/github", content=body, headers=headers)
                    for body, headers in requests
                ]

    try:
        return asyncio.run(run())
    finally:
        app.state.arq = None


def signed_headers(body: bytes, *, delivery: str = "delivery-1") -> dict[str, str]:
    signature = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    return {
        "X-GitHub-Event": "pull_request",
        "X-GitHub-Delivery": delivery,
        "X-Hub-Signature-256": f"sha256={signature}",
        "Content-Type": "application/json",
    }


def test_invalid_signature_is_rejected_before_payload_parsing(
    webhook_environment: None,
) -> None:
    queue = FakeArqRedis()
    response = post_webhooks(
        queue,
        [(b"not-json", {
            "X-GitHub-Event": "pull_request",
            "X-Hub-Signature-256": "sha256=invalid",
        })],
    )[0]

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid webhook signature"}
    assert queue.jobs == []


def test_missing_secret_fails_closed_without_queueing(
    webhook_environment: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queue = FakeArqRedis()
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "")

    response = post_webhooks(queue, [(b"{}", {})])[0]

    assert response.status_code == 503
    assert response.json() == {"detail": "Webhook authentication unavailable"}
    assert queue.jobs == []


@pytest.mark.parametrize("action", ["opened", "synchronize", "reopened"])
def test_supported_pull_request_actions_are_queued(
    webhook_environment: None,
    action: str,
) -> None:
    queue = FakeArqRedis()
    body = f'{{"action":"{action}","pull_request":{{"number":7}}}}'.encode()

    response = post_webhooks(queue, [(body, signed_headers(body))])[0]

    assert response.status_code == 202
    assert response.json() == {"status": "queued"}
    assert len(queue.jobs) == 1
    assert queue.jobs[0]["function"] == "process_pull_request"


def test_redelivery_creates_only_one_job(
    webhook_environment: None,
) -> None:
    queue = FakeArqRedis()
    body = b'{"action":"opened","pull_request":{"number":7}}'
    headers = signed_headers(body, delivery="same-delivery")

    first, second = post_webhooks(queue, [(body, headers), (body, headers)])

    assert first.json() == {"status": "queued"}
    assert second.json() == {"status": "duplicate"}
    assert len(queue.jobs) == 1


def test_non_pull_request_event_is_acknowledged_and_ignored(
    webhook_environment: None,
) -> None:
    queue = FakeArqRedis()
    body = b'{"ref":"refs/heads/main"}'
    headers = signed_headers(body)
    headers["X-GitHub-Event"] = "push"

    response = post_webhooks(queue, [(body, headers)])[0]

    assert response.status_code == 202
    assert response.json() == {"status": "ignored"}
    assert queue.jobs == []


def test_unsupported_pull_request_action_is_acknowledged_and_ignored(
    webhook_environment: None,
) -> None:
    queue = FakeArqRedis()
    body = b'{"action":"closed","pull_request":{"number":7}}'

    response = post_webhooks(queue, [(body, signed_headers(body))])[0]

    assert response.status_code == 202
    assert response.json() == {"status": "ignored"}
    assert queue.jobs == []
