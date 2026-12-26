"""Latency measurement of API streams: timed events, per-stream times, stats, KPI verdicts."""

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from reglens.api.schemas import (
    AnswerEvent,
    DoneEvent,
    ErrorEvent,
    Event,
    StatusEvent,
    sse,
)
from reglens.evaluation.api_latency import (
    TimedEvent,
    group_stats,
    kpis,
    llm_calls,
    read_events,
    summarize_events,
)
from reglens.evaluation.results import timing_stats


def ticking(*seconds: float) -> Iterator[float]:
    yield from seconds


def done(refused_by: str | None = None, **ms: float) -> dict[str, Any]:
    return {"refused_by": refused_by, "grounded": refused_by is None, "pii_masked": {},
            "cache": "off", "latency_ms": ms}  # fmt: skip


def answered_stream() -> list[TimedEvent]:
    return [(5.0, "status", {"stage": "retrieve"}), (900.0, "status", {"stage": "generate"}),
            (2000.0, "sources", {"sources": []}), (2001.0, "answer", {"text": "a"}),
            (2002.0, "answer", {"text": "b"}),
            (2003.0, "done", done(rerank=800.0, total=1999.0))]  # fmt: skip


def record(first: float, total: float, outcome: str = "answered") -> dict[str, Any]:
    return {"first_status": first, "total": total, "outcome": outcome, "generate_status": None,
            "sources": total, "first_answer": total, "server_ms": {"total": total}}  # fmt: skip


def test_each_event_is_timed_when_its_blank_line_arrives() -> None:
    clock = ticking(1.0, 1.5)
    lines = ["event: status", 'data: {"stage": "retrieve"}', "",
             "event: done", 'data: {"x": 1}', ""]  # fmt: skip
    events = list(read_events(lines, lambda: next(clock), t0=0.9))
    assert events == [(100.0, "status", {"stage": "retrieve"}), (600.0, "done", {"x": 1})]


def test_the_api_sse_framing_read_through_httpx_gives_every_event() -> None:
    stream: list[Event] = [StatusEvent(stage="retrieve"), AnswerEvent(text="a b"),
                           DoneEvent(refused_by=None, grounded=True, pii_masked={}, cache="off",
                                     latency_ms={"total": 1.0})]  # fmt: skip
    body = "".join(sse(e) for e in stream)
    transport = httpx.MockTransport(lambda _: httpx.Response(200, text=body))
    with httpx.Client(transport=transport) as http, http.stream("POST", "http://api/") as r:
        events = list(read_events(r.iter_lines(), lambda: 0.0, t0=0.0))
    assert [name for _, name, _ in events] == ["status", "answer", "done"]
    assert events[2][2]["latency_ms"] == {"total": 1.0}


def test_an_answered_stream_gives_the_time_of_each_event_and_the_server_stages() -> None:
    r = summarize_events(answered_stream())
    assert (r["first_status"], r["generate_status"], r["sources"], r["first_answer"],
            r["total"]) == (5.0, 900.0, 2000.0, 2001.0, 2003.0)  # fmt: skip
    assert r["outcome"] == "answered"
    assert r["server_ms"] == {"rerank": 800.0, "total": 1999.0}
    assert r["cache"] == "off" and r["error"] is None


def test_a_refusal_is_its_own_outcome() -> None:
    events = answered_stream()
    events[-1] = (2003.0, "done", done("model", total=1999.0))
    r = summarize_events(events)
    assert (r["outcome"], r["refused_by"], r["grounded"]) == ("refused", "model", False)


def test_an_error_event_or_a_stream_without_done_is_an_error() -> None:
    message = ErrorEvent(message="Internal error.").model_dump()
    r = summarize_events([(5.0, "status", {"stage": "retrieve"}), (40.0, "error", message)])
    assert (r["outcome"], r["error"], r["first_status"], r["server_ms"]) == \
        ("error", "Internal error.", 5.0, {})  # fmt: skip
    r = summarize_events([(5.0, "status", {"stage": "retrieve"})])
    assert (r["outcome"], r["error"]) == ("error", "stream ended without done")


def test_timing_stats_p95_stays_within_the_values_and_handles_tiny_lists() -> None:
    s = timing_stats([float(v) for v in range(1, 101)])
    assert (s["median"], s["max"], s["n"]) == (50.5, 100.0, 100)
    assert s["p95"] is not None and 95.0 <= s["p95"] <= 96.0
    assert timing_stats([7.0]) == {"median": 7.0, "p95": 7.0, "max": 7.0, "n": 1}
    assert timing_stats([]) == {"median": None, "p95": None, "max": None, "n": 0}


def test_first_status_kpi_counts_errors_and_the_total_leaves_them_out() -> None:
    records = [record(10.0, 2000.0), record(20.0, 3000.0), record(30.0, 99_000.0, "error")]
    k = kpis(records)
    assert k["first_status_p95"]["met"] is True
    assert k["first_status_p95"]["value_ms"] is not None and k["first_status_p95"]["value_ms"] > 20
    assert k["total_p95"]["value_ms"] is not None and k["total_p95"]["value_ms"] <= 3000.0
    assert k["total_p95"]["below_gpu_target"] is True
    slow = kpis([record(900.0, 20_000.0), record(950.0, 21_000.0)])
    assert slow["first_status_p95"]["met"] is False
    assert slow["total_p95"]["below_gpu_target"] is False


def test_group_stats_counts_each_stage_only_where_it_ran() -> None:
    a, b = record(10.0, 2000.0), record(20.0, 3000.0)
    a["server_ms"] = {"rerank": 900.0, "total": 2000.0}
    g = group_stats([a, b, record(1.0, 5.0, "error")])
    assert g["server_ms"]["rerank"]["n"] == 1 and g["server_ms"]["total"]["n"] == 2
    assert g["client_ms"]["total"]["n"] == 2 and g["client_ms"]["generate_status"]["n"] == 0


def test_llm_calls_keeps_only_api_calls_of_this_run(tmp_path: Path) -> None:
    log = tmp_path / "llm_calls.jsonl"
    rows = [("2026-12-25T09:59:59+00:00", "api", "ok", 0.5),
            ("2026-12-25T10:00:00+00:00", "api", "ok", 0.0003),
            ("2026-12-25T10:00:05+00:00", "api", "cached", 0.0),
            ("2026-12-25T10:00:06+00:00", "generation_dev", "ok", 0.1)]  # fmt: skip
    log.write_text("".join(json.dumps({"timestamp": t, "run": run, "status": st, "cost_usd": c})
                           + "\n" for t, run, st, c in rows), encoding="utf-8")  # fmt: skip
    since = datetime(2026, 12, 25, 10, 0, 0, tzinfo=UTC)
    assert llm_calls(log, since) == {"statuses": {"ok": 1, "cached": 1}, "cost_usd": 0.0003}
    assert llm_calls(tmp_path / "missing.jsonl", since) == {"statuses": {}, "cost_usd": 0.0}
