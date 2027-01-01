"""The daily spend cap: counted in Redis so it survives a restart and resets by itself.

What matters here is not that a float is stored, but the two failures the cap exists to fix:
a limit that never resets, and a limit a restart clears. The tests therefore read the
counter through a second cap object (a new "process") and look at the next day's key, rather
than trusting the dict.
"""

import asyncio
from datetime import UTC, datetime
from typing import Any

import pytest

from reglens.api.spend import KEY_TTL_SECONDS, RedisDailyCap, cap_from_settings, day_key
from reglens.config import Settings
from reglens.generation.openrouter import BudgetExceededError


class FakeRedis:
    """A dict with the three calls the cap makes (the TTL is recorded, not applied)."""

    def __init__(self) -> None:
        self.data: dict[str, Any] = {}
        self.ttl: dict[str, int] = {}

    async def get(self, name: str) -> Any:
        value = self.data.get(name)
        return None if value is None else str(value).encode()

    async def incrbyfloat(self, name: str, amount: float) -> float:
        self.data[name] = float(self.data.get(name, 0.0)) + amount
        return float(self.data[name])

    async def expire(self, name: str, seconds: int) -> bool:
        self.ttl[name] = seconds
        return True


class DownRedis:
    """Every call fails, as with Redis stopped."""

    def __init__(self) -> None:
        self.calls = 0

    async def get(self, name: str) -> Any:
        self.calls += 1
        raise ConnectionError("refused")

    async def incrbyfloat(self, name: str, amount: float) -> float:
        self.calls += 1
        raise ConnectionError("refused")

    async def expire(self, name: str, seconds: int) -> bool:
        self.calls += 1
        raise ConnectionError("refused")


def capped(cap_usd: float, redis: Any) -> RedisDailyCap:
    return RedisDailyCap(redis, Settings(llm_daily_cap_usd=cap_usd))


def test_the_key_is_the_utc_day_not_the_local_one() -> None:
    late = datetime(2027, 1, 1, 23, 30, tzinfo=UTC)
    assert day_key("reglens:spend:", late) == "reglens:spend:2027-01-01"


def test_a_call_under_the_cap_passes_and_is_counted() -> None:
    cap = capped(1.0, FakeRedis())

    async def run() -> float | None:
        await cap.check(0.01)  # does not raise
        await cap.add(0.25)
        return await cap.spent_today()

    assert asyncio.run(run()) == pytest.approx(0.25)


def test_the_cap_trips_once_the_day_is_spent() -> None:
    cap = capped(1.0, FakeRedis())

    async def run() -> None:
        await cap.add(0.99)
        await cap.check(0.02)

    with pytest.raises(BudgetExceededError) as raised:
        asyncio.run(run())
    assert "today" in str(raised.value)


def test_the_count_survives_a_restart() -> None:
    """The point of the task: a new process must see what the old one spent."""
    redis = FakeRedis()

    async def run() -> None:
        await capped(1.0, redis).add(0.99)
        await capped(1.0, redis).check(0.02)  # a fresh process, same Redis

    with pytest.raises(BudgetExceededError):
        asyncio.run(run())


def test_the_cap_resets_the_next_day_without_a_restart() -> None:
    """Yesterday's spend sits under yesterday's key, so today starts at zero on its own."""
    redis = FakeRedis()
    cap = capped(1.0, redis)
    redis.data[day_key(cap.prefix, datetime(2020, 1, 1, tzinfo=UTC))] = 0.99

    async def run() -> float | None:
        spent = await cap.spent_today()
        await cap.check(0.02)  # does not raise
        return spent

    assert asyncio.run(run()) == 0.0


def test_each_write_refreshes_the_expiry() -> None:
    redis = FakeRedis()
    cap = capped(1.0, redis)
    asyncio.run(cap.add(0.1))
    assert redis.ttl[day_key(cap.prefix)] == KEY_TTL_SECONDS


def test_an_unreachable_redis_fails_open() -> None:
    """The call goes through uncounted: the per-run budget is still a backstop, and a Redis
    hiccup must not take the service down."""
    cap = capped(1.0, DownRedis())

    async def run() -> float | None:
        await cap.check(0.02)  # does not raise
        await cap.add(0.5)  # does not raise
        return await cap.spent_today()

    assert asyncio.run(run()) is None


def test_a_failure_puts_redis_to_sleep_instead_of_asking_every_call() -> None:
    redis = DownRedis()
    cap = capped(1.0, redis)

    async def run() -> None:
        for _ in range(5):
            await cap.check(0.01)

    asyncio.run(run())
    assert redis.calls == 1


def test_an_unreadable_counter_is_treated_as_zero() -> None:
    redis = FakeRedis()
    cap = capped(1.0, redis)
    redis.data[day_key(cap.prefix)] = "not a number"
    assert asyncio.run(cap.spent_today()) == 0.0


def test_a_cap_of_zero_never_checks_or_counts() -> None:
    redis = DownRedis()
    cap = capped(0.0, redis)

    async def run() -> None:
        await cap.check(99.0)  # does not raise
        await cap.add(99.0)

    asyncio.run(run())
    assert redis.calls == 0


def test_a_cap_of_zero_builds_no_cap_at_all() -> None:
    assert cap_from_settings(Settings(llm_daily_cap_usd=0.0)) is None
