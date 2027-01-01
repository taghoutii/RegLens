"""Retry rules, budget stop, cache and call log of the shared LLM client (no network)."""

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from reglens.generation.openrouter import (
    BudgetExceededError,
    DailyCap,
    LLMError,
    OpenRouterClient,
)

Handler = Callable[[httpx.Request], httpx.Response]


def ok(cost: float = 0.002, text: str = "answer") -> httpx.Response:
    return httpx.Response(200, json={
        "model": "m", "provider": "Mistral",
        "choices": [{"message": {"content": text}}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "cost": cost},
    })  # fmt: skip


Built = tuple[OpenRouterClient, list[float]]


def make_client(handler: Handler, tmp_path: Path, *, budget: float = 1.0,
                cache: bool = False, daily_cap: DailyCap | None = None) -> Built:  # fmt: skip
    waits: list[float] = []

    async def no_sleep(seconds: float) -> None:
        waits.append(seconds)

    client = OpenRouterClient(
        api_key="sk-secret-test", base_url="https://openrouter.test/api/v1",
        timeout_seconds=60, max_attempts=3, backoff_seconds=1.0, budget_usd=budget,
        max_concurrency=2, log_file=tmp_path / "calls.jsonl",
        cache_dir=tmp_path / "cache" if cache else None, run="test",
        http=httpx.AsyncClient(transport=httpx.MockTransport(handler)), sleep=no_sleep,
        daily_cap=daily_cap,
    )  # fmt: skip
    return client, waits


def request(i: int = 0) -> dict[str, Any]:
    return OpenRouterClient.body(model="m", messages=[{"role": "user", "content": f"q{i}"}],
                                 temperature=0.0, max_tokens=50)  # fmt: skip


def sequence(*responses: httpx.Response | Exception) -> tuple[Handler, list[int]]:
    calls: list[int] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(1)
        r = responses[min(len(calls), len(responses)) - 1]
        if isinstance(r, Exception):
            raise r
        return r

    return handler, calls


@pytest.mark.parametrize("failure", [
    httpx.Response(429, json={"error": {"message": "rate limited"}}),
    httpx.Response(503, json={"error": {"message": "unavailable"}}),
    httpx.ReadTimeout("slow"),
])  # fmt: skip
def test_429_5xx_and_timeouts_are_retried(tmp_path: Path, failure: Any) -> None:
    handler, calls = sequence(failure, ok())
    client, waits = make_client(handler, tmp_path)
    result = asyncio.run(client.chat(request()))
    assert result.text == "answer" and result.attempts == 2 and len(calls) == 2
    assert len(waits) == 1 and 0.5 <= waits[0] <= 1.5  # first backoff, with jitter


@pytest.mark.parametrize("status", [400, 401, 402])
def test_other_errors_stop_at_once(tmp_path: Path, status: int) -> None:
    handler, calls = sequence(httpx.Response(status, json={"error": {"message": "no"}}))
    client, waits = make_client(handler, tmp_path)
    with pytest.raises(LLMError, match=str(status)):
        asyncio.run(client.chat(request()))
    assert len(calls) == 1 and waits == []


def test_at_most_three_attempts_with_growing_waits(tmp_path: Path) -> None:
    handler, calls = sequence(httpx.Response(502, json={}))
    client, waits = make_client(handler, tmp_path)
    with pytest.raises(LLMError, match="3 attempts"):
        asyncio.run(client.chat(request()))
    assert len(calls) == 3 and len(waits) == 2
    assert 0.5 <= waits[0] <= 1.5 and 1.0 <= waits[1] <= 3.0


def test_retry_after_is_respected(tmp_path: Path) -> None:
    handler, _ = sequence(httpx.Response(429, headers={"retry-after": "7"}, json={}), ok())
    client, waits = make_client(handler, tmp_path)
    asyncio.run(client.chat(request()))
    assert waits == [7.0]


def test_an_error_inside_a_200_answer_is_not_a_success(tmp_path: Path) -> None:
    handler, calls = sequence(
        httpx.Response(200, json={"error": {"code": 402, "message": "credits"}})
    )
    client, _ = make_client(handler, tmp_path)
    with pytest.raises(LLMError, match="402"):
        asyncio.run(client.chat(request()))
    assert len(calls) == 1


def test_the_budget_stops_before_a_call_that_could_exceed_it(tmp_path: Path) -> None:
    handler, calls = sequence(ok(cost=0.03))
    client, _ = make_client(handler, tmp_path, budget=0.10)

    async def run() -> int:
        done = 0
        with pytest.raises(BudgetExceededError):
            for i in range(10):
                await client.chat(request(i))
                done += 1
        return done

    done = asyncio.run(run())
    # 3 calls cost 0.09; a 4th (up to 0.03 more) could pass 0.10, so it is never sent.
    assert done == 3 and len(calls) == 3
    assert client.usage.cost_usd == pytest.approx(0.09)


def test_a_rerun_reads_answers_from_the_cache_for_free(tmp_path: Path) -> None:
    handler, calls = sequence(ok(cost=0.01))
    first, _ = make_client(handler, tmp_path, cache=True)
    asyncio.run(first.chat(request()))
    second, _ = make_client(handler, tmp_path, cache=True)
    again = asyncio.run(second.chat(request()))
    assert again.text == "answer" and again.cached and again.cost_usd == 0.0
    assert len(calls) == 1 and second.usage.cost_usd == 0.0


def test_a_cache_only_client_answers_from_the_cache_and_never_sends(tmp_path: Path) -> None:
    handler, calls = sequence(ok(cost=0.01))
    first, _ = make_client(handler, tmp_path, cache=True)
    asyncio.run(first.chat(request(0)))
    replay, _ = make_client(handler, tmp_path, cache=True)
    replay.cache_only = True
    assert asyncio.run(replay.chat(request(0))).cached
    with pytest.raises(LLMError, match="not in the response cache"):
        asyncio.run(replay.chat(request(1)))
    assert len(calls) == 1 and replay.usage.calls == 0


def test_the_log_has_one_line_per_call_and_never_the_key(tmp_path: Path) -> None:
    handler, _ = sequence(httpx.Response(429, json={}), ok(cost=0.004))
    client, _ = make_client(handler, tmp_path)
    asyncio.run(client.chat(request()))
    text = (tmp_path / "calls.jsonl").read_text(encoding="utf-8")
    assert "sk-secret-test" not in text
    (line,) = [json.loads(x) for x in text.splitlines()]
    assert line["provider"] == "Mistral" and line["attempts"] == 2
    assert line["cost_usd"] == 0.004 and line["input_tokens"] == 100 and line["status"] == "ok"
    assert {"timestamp", "model", "latency_seconds", "output_tokens"} <= set(line)


def test_provider_routing_disables_fallbacks() -> None:
    body = OpenRouterClient.body(model="m", messages=[], temperature=0.0, max_tokens=5,
                                 providers=["mistral"], reasoning_effort="low")  # fmt: skip
    assert body["provider"] == {"only": ["mistral"], "allow_fallbacks": False}
    assert body["reasoning"]["effort"] == "low" and body["temperature"] == 0.0


def sse(*events: dict[str, Any]) -> httpx.Response:
    lines = [": OPENROUTER PROCESSING"] + [f"data: {json.dumps(e)}" for e in events]
    return httpx.Response(200, text="\n\n".join(lines + ["data: [DONE]"]) + "\n\n",
                          headers={"content-type": "text/event-stream"})  # fmt: skip


def test_streaming_joins_tokens_and_records_the_first_token_time(tmp_path: Path) -> None:
    handler, _ = sequence(sse(
        {"model": "m", "provider": "Mistral", "choices": [{"delta": {"content": "Hello"}}]},
        {"choices": [{"delta": {"content": " world"}}]},
        {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 2, "cost": 0.001}},
    ))  # fmt: skip
    client, _ = make_client(handler, tmp_path)
    body = OpenRouterClient.body(model="m", messages=[], temperature=0.0, max_tokens=5,
                                 stream=True)  # fmt: skip
    result = asyncio.run(client.chat(body))
    assert result.text == "Hello world" and result.provider == "Mistral"
    assert result.first_token_seconds is not None and result.cost_usd == 0.001


def test_a_stream_is_retried_only_before_its_first_token(tmp_path: Path) -> None:
    handler, calls = sequence(httpx.Response(503, json={}), sse(
        {"choices": [{"delta": {"content": "Hi"}}]},
        {"error": {"code": 502, "message": "provider dropped"}},
    ))  # fmt: skip
    client, _ = make_client(handler, tmp_path)
    body = OpenRouterClient.body(model="m", messages=[], temperature=0.0, max_tokens=5,
                                 stream=True)  # fmt: skip
    with pytest.raises(LLMError, match="interrupted"):
        asyncio.run(client.chat(body))
    assert len(calls) == 2  # one retry for the 503, none after the first token


class RecordingCap:
    """Stands in for the Redis cap: records what the client asked and what it credited."""

    def __init__(self, trip: bool = False) -> None:
        self.checked: list[float] = []
        self.added: list[float] = []
        self.trip = trip

    async def check(self, estimate_usd: float) -> None:
        self.checked.append(estimate_usd)
        if self.trip:
            raise BudgetExceededError("today's cap is spent")

    async def add(self, cost_usd: float) -> None:
        self.added.append(cost_usd)


def test_a_daily_cap_is_consulted_and_credited_with_the_real_cost(tmp_path: Path) -> None:
    handler, calls = sequence(ok(cost=0.004))
    cap = RecordingCap()
    client, _ = make_client(handler, tmp_path, daily_cap=cap)
    asyncio.run(client.chat(request()))
    assert len(calls) == 1
    assert cap.checked and cap.added == [0.004]  # the cost OpenRouter reported, not the estimate


def test_a_spent_daily_cap_stops_the_call_before_it_is_sent(tmp_path: Path) -> None:
    handler, calls = sequence(ok())
    client, _ = make_client(handler, tmp_path, daily_cap=RecordingCap(trip=True))
    with pytest.raises(BudgetExceededError):
        asyncio.run(client.chat(request()))
    assert calls == []  # nothing reached the network


def test_without_a_daily_cap_nothing_changes(tmp_path: Path) -> None:
    """Every script builds the client without a cap; it must behave exactly as before."""
    handler, calls = sequence(ok())
    client, _ = make_client(handler, tmp_path)
    asyncio.run(client.chat(request()))
    assert len(calls) == 1
