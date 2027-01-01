"""The one client for every LLM call (Ragas question writing, judge, generator).

Every call goes through `OpenRouterClient.chat`, which applies the same rules:
  - a timeout per call; retries only on 429, 5xx and timeouts, at most `max_attempts`
    attempts, exponential backoff with jitter (Retry-After respected); any other error
    (400, 401, 402...) stops at once with `LLMError`;
  - a budget per run: before a call, the spent cost plus the cost of the most expensive
    call so far (one cent before any call) must stay within the budget, otherwise
    `BudgetExceededError` is raised and nothing is sent;
  - optionally a daily cap that outlives the process (`daily_cap`, implemented on Redis in
    `reglens.api.spend`): checked before a call and credited after one, raising the same
    `BudgetExceededError`. Absent by default, so scripts keep the per-run budget alone;
  - a response cache keyed by the request: a rerun after a crash pays only for the
    calls that had not answered; with `cache_only`, a request missing from the cache
    raises `LLMError` and nothing is sent (replaying a run at no cost);
  - one JSON line per call in the call log (timestamp, model, provider, tokens, cost
    reported by OpenRouter, latency, attempts, status). The API key is never logged.
"""

import asyncio
import hashlib
import json
import logging
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import httpx

logger = logging.getLogger(__name__)

RETRYABLE = {429, 500, 502, 503, 504}


class LLMError(RuntimeError):
    """A call failed in a way a retry cannot fix (bad request, auth, credits...)."""


class BudgetExceededError(RuntimeError):
    """The next call could take the run over its budget; nothing was sent."""


class DailyCap(Protocol):
    """A spend counter that outlives the process, so a restart does not clear the day.

    `reglens.api.spend.RedisDailyCap` implements it. Both methods are expected to fail
    open: an unreachable counter lets the call through rather than taking the service down,
    because the per-run budget is still a backstop.
    """

    async def check(self, estimate_usd: float) -> None:
        """Raise `BudgetExceededError` when this call could take the day past its cap."""
        ...

    async def add(self, cost_usd: float) -> None:
        """Count a call that went through."""
        ...


@dataclass
class Completion:
    text: str
    model: str
    provider: str | None
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_seconds: float
    attempts: int
    cached: bool
    first_token_seconds: float | None = None  # streamed calls only (time to first token)


@dataclass
class Usage:
    calls: int = 0
    cached: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


class OpenRouterClient:
    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        timeout_seconds: float,
        max_attempts: int,
        backoff_seconds: float,
        budget_usd: float,
        max_concurrency: int,
        log_file: Path | None,
        cache_dir: Path | None,
        run: str,
        http: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        first_call_estimate_usd: float = 0.01,
        cache_only: bool = False,
        daily_cap: DailyCap | None = None,
    ) -> None:
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.timeout = timeout_seconds
        self.max_attempts = max_attempts
        self.backoff = backoff_seconds
        self.budget = budget_usd
        self.log_file = log_file
        self.cache_dir = cache_dir
        self.run = run
        self.cache_only = cache_only
        self.daily_cap = daily_cap
        self._http = http or httpx.AsyncClient()
        self._sleep = sleep
        self._slots = asyncio.Semaphore(max_concurrency)
        self.usage = Usage()
        self._reserved = 0.0
        # Cost assumed for the next call: the most expensive call so far (a cent at first).
        self._max_call_cost = first_call_estimate_usd

    @staticmethod
    def body(*, model: str, messages: list[dict[str, str]], temperature: float,
             max_tokens: int, providers: list[str] | None = None,
             reasoning_effort: str | None = None,
             response_format: dict[str, Any] | None = None,
             stream: bool = False) -> dict[str, Any]:  # fmt: skip
        """The request sent to OpenRouter (also the cache key)."""
        body: dict[str, Any] = {"model": model, "messages": messages,
                                "temperature": temperature, "max_tokens": max_tokens,
                                "usage": {"include": True}}  # fmt: skip
        if providers:
            body["provider"] = {"only": providers, "allow_fallbacks": False}
        if reasoning_effort:
            body["reasoning"] = {"effort": reasoning_effort, "exclude": True}
        if response_format:
            body["response_format"] = response_format
        if stream:
            body["stream"] = True
        return body

    @staticmethod
    def request_key(body: dict[str, Any]) -> str:
        """Hash of the full request: the response cache key (also used to resume a run)."""
        return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()

    async def chat(self, body: dict[str, Any]) -> Completion:
        key = self.request_key(body)
        cached = self._read_cache(key)
        if cached is not None:
            self.usage.cached += 1
            self._log(body["model"], cached, "cached")
            return cached
        if self.cache_only:
            raise LLMError("not in the response cache (cache-only run): nothing sent")
        estimate = self._max_call_cost
        if self.usage.cost_usd + self._reserved + estimate > self.budget:
            raise BudgetExceededError(
                f"spent ${self.usage.cost_usd:.4f} of ${self.budget:.2f}; the next call "
                f"(up to ${estimate:.4f}) could exceed the budget"
            )
        if self.daily_cap is not None:
            await self.daily_cap.check(estimate)
        self._reserved += estimate
        try:
            async with self._slots:
                completion = await self._send(body)
        finally:
            self._reserved -= estimate
        self._max_call_cost = max(self._max_call_cost, completion.cost_usd)
        self.usage.calls += 1
        self.usage.input_tokens += completion.input_tokens
        self.usage.output_tokens += completion.output_tokens
        self.usage.cost_usd += completion.cost_usd
        if self.daily_cap is not None:
            await self.daily_cap.add(completion.cost_usd)
        self._write_cache(key, completion)
        self._log(body["model"], completion, "ok")
        return completion

    async def _send(self, body: dict[str, Any]) -> Completion:
        t0 = time.perf_counter()
        for attempt in range(1, self.max_attempts + 1):
            wait: float | None = None
            try:
                if body.get("stream"):
                    result = await self._stream_once(body, t0, attempt)
                    if isinstance(result, Completion):
                        return result
                    status, message, retry_after = result
                else:
                    resp = await self._http.post(self.url, json=body, headers=self._headers,
                                                 timeout=self.timeout)  # fmt: skip
                    data = resp.json() if resp.content else {}
                    # OpenRouter may answer 200 with an error from the provider.
                    error = data.get("error") if isinstance(data.get("error"), dict) else None
                    status = int(error.get("code") or resp.status_code) if error \
                        else resp.status_code  # fmt: skip
                    if status == 200:
                        return self._completion(data, body["model"], time.perf_counter() - t0,
                                                attempt)  # fmt: skip
                    message = str((error or {}).get("message", resp.text))[:300]
                    retry_after = resp.headers.get("retry-after")
                if status not in RETRYABLE:
                    self._log_failure(body["model"], status, attempt, t0)
                    raise LLMError(f"HTTP {status}: {message}")
                wait = float(retry_after) if retry_after and retry_after.isdigit() else None
                reason = f"HTTP {status}"
            except httpx.TimeoutException:
                reason = "timeout"
            if attempt == self.max_attempts:
                self._log_failure(body["model"], reason, attempt, t0)
                raise LLMError(f"{reason} after {attempt} attempts")
            delay = wait if wait is not None else \
                self.backoff * 2 ** (attempt - 1) * random.uniform(0.5, 1.5)  # fmt: skip
            logger.warning("%s on %s, attempt %d; retrying in %.1f s", reason, body["model"],
                           attempt, delay)  # fmt: skip
            await self._sleep(delay)
        raise AssertionError("unreachable")

    async def _stream_once(self, body: dict[str, Any], t0: float,
                           attempt: int) -> Completion | tuple[int, str, str | None]:  # fmt: skip
        """One streamed attempt: the completion, or (status, message, retry-after) of an
        error received before the first token. An error after it stops the call."""
        async with self._http.stream("POST", self.url, json=body, headers=self._headers,
                                     timeout=self.timeout) as resp:  # fmt: skip
            if resp.status_code != 200:
                raw = await resp.aread()
                data = json.loads(raw) if raw else {}
                err: dict[str, Any] = data["error"] if isinstance(data.get("error"), dict) \
                    else {}  # fmt: skip
                return resp.status_code, str(err.get("message", raw[:300])), \
                    resp.headers.get("retry-after")  # fmt: skip
            parts: list[str] = []
            first: float | None = None
            usage: dict[str, Any] = {}
            model, provider = body["model"], None
            async for line in resp.aiter_lines():
                if not line.startswith("data: "):
                    continue  # keep-alive comments
                payload = line[6:].strip()
                if payload == "[DONE]":
                    break
                chunk = json.loads(payload)
                if isinstance(chunk.get("error"), dict):
                    message = str(chunk["error"].get("message", ""))[:300]
                    if not parts:
                        return int(chunk["error"].get("code") or 500), message, None
                    self._log_failure(body["model"], "error after first token", attempt, t0)
                    raise LLMError(f"stream interrupted: {message}")
                model = chunk.get("model", model)
                provider = chunk.get("provider", provider)
                usage = chunk.get("usage") or usage
                for choice in chunk.get("choices", []):
                    text = (choice.get("delta") or {}).get("content")
                    if text:
                        first = first if first is not None else time.perf_counter() - t0
                        parts.append(text)
        return Completion(
            text="".join(parts), model=model, provider=provider,
            input_tokens=int(usage.get("prompt_tokens", 0)),
            output_tokens=int(usage.get("completion_tokens", 0)),
            cost_usd=float(usage.get("cost", 0.0)),
            latency_seconds=round(time.perf_counter() - t0, 3), attempts=attempt, cached=False,
            first_token_seconds=round(first, 3) if first is not None else None,
        )  # fmt: skip

    @staticmethod
    def _completion(data: dict[str, Any], model: str, latency: float,
                    attempts: int) -> Completion:  # fmt: skip
        usage = data.get("usage") or {}
        return Completion(
            text=data["choices"][0]["message"].get("content") or "",
            model=data.get("model", model),
            provider=data.get("provider"),
            input_tokens=int(usage.get("prompt_tokens", 0)),
            output_tokens=int(usage.get("completion_tokens", 0)),
            cost_usd=float(usage.get("cost", 0.0)),
            latency_seconds=round(latency, 3),
            attempts=attempts,
            cached=False,
        )

    # ---------- cache and log ----------

    def _read_cache(self, key: str) -> Completion | None:
        path = self.cache_dir / f"{key}.json" if self.cache_dir else None
        if path is None or not path.exists():
            return None
        saved = json.loads(path.read_text(encoding="utf-8"))
        return Completion(**{**saved, "cached": True, "cost_usd": 0.0, "attempts": 0})

    def _write_cache(self, key: str, completion: Completion) -> None:
        if self.cache_dir is None:
            return
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.cache_dir / f"{key}.tmp"
        tmp.write_text(json.dumps(completion.__dict__, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.cache_dir / f"{key}.json")

    def _log(self, model: str, c: Completion, status: str) -> None:
        self._append({"model": c.model or model, "provider": c.provider,
                      "input_tokens": c.input_tokens, "output_tokens": c.output_tokens,
                      "cost_usd": c.cost_usd, "latency_seconds": c.latency_seconds,
                      "attempts": c.attempts, "status": status})  # fmt: skip

    def _log_failure(self, model: str, status: int | str, attempts: int, t0: float) -> None:
        self._append({"model": model, "provider": None, "input_tokens": 0,
                      "output_tokens": 0, "cost_usd": 0.0,
                      "latency_seconds": round(time.perf_counter() - t0, 3),
                      "attempts": attempts, "status": f"error {status}"})  # fmt: skip

    def _append(self, record: dict[str, Any]) -> None:
        if self.log_file is None:
            return
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        line = {"timestamp": datetime.now(UTC).isoformat(timespec="seconds"), "run": self.run,
                **record}  # fmt: skip
        with self.log_file.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line) + "\n")

    async def aclose(self) -> None:
        await self._http.aclose()


def client_from_settings(run: str, budget_usd: float | None = None, cache: bool = True,
                         cache_only: bool = False,
                         daily_cap: DailyCap | None = None) -> OpenRouterClient:  # fmt: skip
    """The shared client configured from settings (`run` names the run in the call log;
    `cache=False` makes every call live, e.g. to measure latency; `cache_only=True`
    answers from the cache only and never sends a request; `daily_cap` adds a spend counter
    that outlives the process, and is left out by every script)."""
    from reglens.config import get_settings

    s = get_settings()
    if not s.openrouter_api_key.get_secret_value():
        raise LLMError("OPENROUTER_API_KEY is not set")
    return OpenRouterClient(
        api_key=s.openrouter_api_key.get_secret_value(), base_url=s.openrouter_base_url,
        timeout_seconds=s.llm_timeout_seconds, max_attempts=s.llm_max_attempts,
        backoff_seconds=s.llm_backoff_seconds,
        budget_usd=budget_usd if budget_usd is not None else s.llm_budget_usd,
        max_concurrency=s.llm_max_concurrency, log_file=s.llm_log_file,
        cache_dir=s.llm_cache_dir if cache else None, run=run, cache_only=cache_only,
        daily_cap=daily_cap,
    )  # fmt: skip
