"""Signed GitHub webhook endpoint."""

import hashlib
import hmac
import json
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from backend.app.config import Settings
from backend.app.queue import ArqQueue, QueueUnavailable, enqueue_pull_request


router = APIRouter()

_INVALID_SIGNATURE = "Invalid webhook signature"
_AUTH_UNAVAILABLE = "Webhook authentication unavailable"
_INVALID_PAYLOAD = "Invalid webhook payload"
_QUEUE_UNAVAILABLE = "Webhook queue unavailable"
_QUEUED_ACTIONS = {"opened", "synchronize", "reopened"}


def verify_signature(body: bytes, signature: str, secret: str) -> bool:
    """Verify GitHub's SHA-256 signature without a timing-sensitive comparison."""
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    try:
        supplied = signature.encode("ascii")
    except UnicodeEncodeError:
        supplied = b""
    return hmac.compare_digest(expected.encode("ascii"), supplied)


@router.post("/webhooks/github", status_code=202, tags=["webhooks"])
async def receive_github_webhook(request: Request) -> dict[str, str]:
    """Authenticate first, filter event types, then enqueue without doing review work."""
    secret = Settings.from_env().github_webhook_secret
    if not secret or not secret.strip():
        raise HTTPException(status_code=503, detail=_AUTH_UNAVAILABLE)

    body = await request.body()
    signature = request.headers.get("x-hub-signature-256", "")
    if not verify_signature(body, signature, secret):
        raise HTTPException(status_code=401, detail=_INVALID_SIGNATURE)

    try:
        event: Any = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail=_INVALID_PAYLOAD) from None
    if not isinstance(event, dict):
        raise HTTPException(status_code=400, detail=_INVALID_PAYLOAD)

    if request.headers.get("x-github-event") != "pull_request":
        return {"status": "ignored"}
    if event.get("action") not in _QUEUED_ACTIONS:
        return {"status": "ignored"}

    delivery_id = request.headers.get("x-github-delivery", "").strip()
    if not delivery_id:
        raise HTTPException(status_code=400, detail="Missing delivery ID")

    queue: ArqQueue | None = getattr(request.app.state, "arq", None)
    if queue is None:
        raise HTTPException(status_code=503, detail=_QUEUE_UNAVAILABLE)

    try:
        queued = await enqueue_pull_request(queue, delivery_id, event)
    except QueueUnavailable:
        raise HTTPException(status_code=503, detail=_QUEUE_UNAVAILABLE) from None

    return {"status": "queued" if queued else "duplicate"}
