"""Daily LLM spend cap, counted in Redis.

The client's own budget (`llm_budget_usd`) lives in memory on the client object, which in
the API lives as long as the process. That makes it useless as a *daily* limit: reaching it
stops every question until someone restarts the container, and the restart clears the
counter, so the limit is bypassed by the very action it forces. This counter fixes both
ends: one key per calendar day (UTC), incremented with the real cost reported by
OpenRouter, expiring on its own two days later. No scheduler, no restart.

Both halves fail open, as the answer cache does: an unreachable Redis lets the call through
uncounted rather than taking the service down. The per-run budget is still a backstop, and
the cost of a Redis hiccup during a demo is worse than the dollar it protects. A failure
puts the counter to sleep for `cache_retry_seconds`, so a Redis that is down is asked once,
not once per call.

The cap raises `BudgetExceededError`, the same exception as the per-run budget, so the API
already turns it into the spending-limit `error` event without a change in `service.py`.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, TypeVar

from redis.asyncio import Redis

from reglens.config import Settings
from reglens.generation.openrouter import BudgetExceededError

logger = logging.getLogger("reglens.api.spend")

T = TypeVar("T")

# A day's key outlives the day itself, so a late call cannot resurrect a fresh counter for
# yesterday and a human can still read what was spent.
KEY_TTL_SECONDS = 172_800  # 48 h


def day_key(prefix: str, now: datetime | None = None) -> str:
    """`reglens:spend:2027-01-01` — the calendar day in UTC, not the local day: the cap must
    not move with the machine's timezone."""
    moment = now or datetime.now(UTC)
    return f"{prefix}{moment.astimezone(UTC).date().isoformat()}"


class RedisDailyCap:
    """The day's spend on Redis: one float per day, `spend_prefix` + the ISO date."""

    def __init__(self, redis: Any, settings: Settings) -> None:
        self.redis = redis
        self.prefix = settings.spend_prefix
        self.cap = settings.llm_daily_cap_usd
        self.timeout = settings.cache_timeout_seconds
        self.retry = settings.cache_retry_seconds
        self._down_until = 0.0  # monotonic time before which Redis is not called

    async def _guarded(self, what: str, call: Callable[[], Awaitable[T]]) -> tuple[bool, T | None]:
        """(True, the call's result), or (False, None) when Redis is down or failed; never
        raises."""
        if time.monotonic() < self._down_until:
            return False, None
        try:
            return True, await asyncio.wait_for(call(), self.timeout)
        except Exception as e:  # the call goes through, uncounted
            logger.warning("spend %s failed: %s; cap unenforced for %g s", what,
                           type(e).__name__, self.retry)  # fmt: skip
            self._down_until = time.monotonic() + self.retry
            return False, None

    async def spent_today(self) -> float | None:
        """What the day has cost so far, or None when Redis could not say."""
        key = day_key(self.prefix)
        ok, raw = await self._guarded("read", lambda: self.redis.get(key))
        if not ok:
            return None
        if raw is None:
            return 0.0
        try:
            return float(raw)
        except (TypeError, ValueError):
            logger.warning("spend counter unreadable at %s: treated as zero", key)
            return 0.0

    async def check(self, estimate_usd: float) -> None:
        """Raise `BudgetExceededError` when this call could take the day past the cap."""
        if self.cap <= 0:
            return
        spent = await self.spent_today()
        if spent is None:  # fail open
            return
        if spent + estimate_usd > self.cap:
            raise BudgetExceededError(
                f"spent ${spent:.4f} of today's ${self.cap:.2f} cap; the next call "
                f"(up to ${estimate_usd:.4f}) could exceed it"
            )

    async def add(self, cost_usd: float) -> None:
        """Count a call that went through. Refreshes the key's expiry on every write, which
        is what keeps a busy day's counter alive for the whole day."""
        if self.cap <= 0 or cost_usd <= 0:
            return
        key = day_key(self.prefix)

        async def write() -> None:
            await self.redis.incrbyfloat(key, cost_usd)
            await self.redis.expire(key, KEY_TTL_SECONDS)

        await self._guarded("write", write)

    async def aclose(self) -> None:
        try:
            await self.redis.aclose()
        except Exception as e:
            logger.warning("spend close failed: %s", type(e).__name__)


def cap_from_settings(settings: Settings) -> RedisDailyCap | None:
    """The cap, or None when it is turned off.

    Its own Redis connection, not the answer cache's: the cap has to hold when
    `CACHE_ENABLED=false`, which is exactly when someone is debugging and calls cost money.
    """
    if settings.llm_daily_cap_usd <= 0:
        logger.info("daily spend cap off (LLM_DAILY_CAP_USD=%g)", settings.llm_daily_cap_usd)
        return None
    redis = Redis.from_url(settings.redis_url, socket_timeout=settings.cache_timeout_seconds,
                           socket_connect_timeout=settings.cache_timeout_seconds)  # fmt: skip
    logger.info("daily spend cap $%.2f, counted in Redis", settings.llm_daily_cap_usd)
    return RedisDailyCap(redis, settings)
