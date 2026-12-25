"""Latency of API streams: timed server-sent events, per-stream times, KPI verdicts.

Measurement code only (scripts/measure/measure_api_latency.py): nothing in the pipeline
imports it.
"""

import json
import statistics
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

# Measurement constants: the latency KPI limits (first status event P95 < 800 ms; total
# P95 < 3.5 s, a target for GPU hardware) and the client times reported per stream.
FIRST_STATUS_P95_MS = 800.0
TOTAL_P95_GPU_TARGET_MS = 3500.0
CLIENT_TIMES = ("first_status", "generate_status", "sources", "first_answer", "total")

TimedEvent = tuple[float, str, Any]  # (ms since the request, event name, data)


def read_events(lines: Iterable[str], clock: Callable[[], float],
                t0: float) -> Iterator[TimedEvent]:  # fmt: skip
    """The server-sent events of a stream, each timed when its closing blank line arrives."""
    name, data = "", ""
    for line in lines:
        if line.startswith("event: "):
            name = line.removeprefix("event: ")
        elif line.startswith("data: "):
            data = line.removeprefix("data: ")
        elif line == "" and name:
            yield round((clock() - t0) * 1000, 1), name, json.loads(data)
            name, data = "", ""


def summarize_events(events: list[TimedEvent]) -> dict[str, Any]:
    """Client times (ms) of one stream, the server's stage times and the outcome."""

    def first(name: str, stage: str | None = None) -> float | None:
        return next((ms for ms, n, d in events if n == name
                     and (stage is None or d.get("stage") == stage)), None)  # fmt: skip

    done = next((d for _, n, d in events if n == "done"), None)
    error = next((d["message"] for _, n, d in events if n == "error"), None)
    if error is not None:
        outcome = "error"
    elif done is None:
        outcome, error = "error", "stream ended without done"
    else:
        outcome = "refused" if done["refused_by"] else "answered"
    return {
        "first_status": first("status"),
        "generate_status": first("status", "generate"),
        "sources": first("sources"),
        "first_answer": first("answer"),
        "total": events[-1][0] if events else None,
        "outcome": outcome,
        "refused_by": done["refused_by"] if done else None,
        "grounded": done["grounded"] if done else None,
        "cache": done["cache"] if done else None,
        "server_ms": done["latency_ms"] if done else {},
        "error": error,
    }  # fmt: skip


def stats(values: list[float]) -> dict[str, float | None]:
    """Median, P95 (inclusive quantiles: never above the maximum), max and n; with fewer
    than two values, the value itself (None when there is none)."""
    if len(values) < 2:
        v = values[0] if values else None
        return {"median": v, "p95": v, "max": v, "n": len(values)}
    return {"median": round(statistics.median(values), 1),
            "p95": round(statistics.quantiles(values, n=20, method="inclusive")[-1], 1),
            "max": round(max(values), 1), "n": len(values)}  # fmt: skip


def group_stats(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Client times and server stages of the records (those without an error)."""
    ok = [r for r in records if r["outcome"] != "error"]
    stages = sorted({s for r in ok for s in r["server_ms"]})
    return {
        "client_ms": {t: stats([r[t] for r in ok if r[t] is not None]) for t in CLIENT_TIMES},
        "server_ms": {s: stats([r["server_ms"][s] for r in ok if s in r["server_ms"]])
                      for s in stages},
    }  # fmt: skip


def kpis(records: list[dict[str, Any]]) -> dict[str, Any]:
    """First status event: every stream that got one, errors included (it is sent before
    any work); total: questions without an error."""
    first = stats([r["first_status"] for r in records if r["first_status"] is not None])["p95"]
    total = stats([r["total"] for r in records if r["outcome"] != "error"])["p95"]
    return {
        "first_status_p95": {"value_ms": first, "limit_ms": FIRST_STATUS_P95_MS,
                             "met": first is not None and first < FIRST_STATUS_P95_MS},
        "total_p95": {"value_ms": total, "gpu_target_ms": TOTAL_P95_GPU_TARGET_MS,
                      "below_gpu_target": total is not None and total < TOTAL_P95_GPU_TARGET_MS,
                      "hardware": "laptop CPU (the target is for GPU hardware)"},
    }  # fmt: skip


def llm_calls(log_file: Path, since: datetime) -> dict[str, Any]:
    """The server's generator calls of this run, from the shared LLM call log."""
    statuses: dict[str, int] = {}
    cost = 0.0
    if log_file.exists():
        for line in log_file.read_text(encoding="utf-8").splitlines():
            c = json.loads(line)
            if c["run"] != "api" or datetime.fromisoformat(c["timestamp"]) < since:
                continue
            statuses[c["status"]] = statuses.get(c["status"], 0) + 1
            cost += c["cost_usd"]
    return {"statuses": statuses, "cost_usd": round(cost, 5)}
