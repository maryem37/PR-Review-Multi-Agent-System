import asyncio

import fakeredis

from backend.app.queue import QueueBusy, enqueue_pull_request


class FakeArqRedis(fakeredis.FakeAsyncRedis):
    def __init__(self) -> None:
        super().__init__()
        self.jobs: list[tuple[str, str]] = []

    async def enqueue_job(self, function: str, event: dict[str, object], *, _job_id: str) -> object:
        self.jobs.append((function, _job_id))
        return object()


def test_same_delivery_is_idempotent_with_fake_redis() -> None:
    async def run() -> None:
        redis = FakeArqRedis()
        event: dict[str, object] = {"action": "opened"}

        first = await enqueue_pull_request(redis, "delivery-1", event)
        second = await enqueue_pull_request(redis, "delivery-1", event)

        assert first is True
        assert second is False
        assert len(redis.jobs) == 1
        await redis.aclose()

    asyncio.run(run())


def test_concurrent_redelivery_never_creates_two_jobs() -> None:
    async def run() -> None:
        redis = FakeArqRedis()
        event: dict[str, object] = {"action": "opened"}
        results = await asyncio.gather(
            enqueue_pull_request(redis, "delivery-race", event),
            enqueue_pull_request(redis, "delivery-race", event),
            return_exceptions=True,
        )

        assert sum(result is True for result in results) == 1
        assert all(result is False or isinstance(result, QueueBusy) for result in results if result is not True)
        assert len(redis.jobs) == 1
        await redis.aclose()

    asyncio.run(run())
