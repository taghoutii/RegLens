"""Measure live latency through the API on the golden questions (live LLM calls, paid).

The script starts nothing: it runs against a uvicorn server already started with the
answer cache, the LLM response cache and tracing off, and a budget cap (PowerShell,
repository root, virtual environment active, `docker compose up -d` for Qdrant):
    $env:CACHE_ENABLED="false"; $env:API_LLM_CACHE="false"; $env:API_TRACING="false"
    $env:LLM_BUDGET_USD="0.05"
    uvicorn reglens.api.app:app --port 8000
then, in another terminal, once /api/v1/health answers 200:
    python scripts/measure/measure_api_latency.py            # dev questions + 3 pairs
    python scripts/measure/measure_api_latency.py --pairs 0  # no simultaneous pairs

Each golden question of the split is sent once, one at a time, with its language, to
POST /api/v1/ask; the server-sent events are read as they arrive. Per question, on the
client clock (from just before the request): time to the first `status` event, to the
`generate` status, to `sources`, to the first `answer` chunk, and to the end of the
stream (total); plus the server's `done.latency_ms` per stage, `refused_by` and any
`error`. The first status event is sent before any work, so it measures responsiveness;
with verify-then-stream, sources, the first answer chunk and the end come together.

Then `--pairs` pairs of answered questions are sent at the same time: the API has one
pipeline worker, so the second question of a pair waits for the first one.

Checks on the server setup: every `done.cache` must be "off", and the server's LLM call
log (data/logs/llm_calls.jsonl, run "api", since the start of this script) must show no
cached call; the run stops after the first question otherwise, and on a budget error.
Tracing cannot be seen from the client: it is recorded as declared.

Reported, median and P95 (overall, answered, refused): the client times and the server
stages, with the KPI verdicts (first status event P95 < 800 ms; total P95 against the
3.5 s GPU target, reported as measured on this CPU). Writes
results/<date>_api_latency_<split>.json.
"""

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx

from reglens.config import get_settings
from reglens.evaluation.api_latency import (
    CLIENT_TIMES,
    group_stats,
    kpis,
    llm_calls,
    read_events,
    summarize_events,
)
from reglens.evaluation.golden_set import Question, load
from reglens.evaluation.results import add_split_argument, timing_stats, write_result

# Measurement constants: the client time limit (above the server's 120 s limit per
# question, so the server's error event arrives first) and the server's budget message.
CLIENT_TIMEOUT_S = 300.0
BUDGET_MESSAGE = "spending limit"


class SetupError(RuntimeError):
    """The server is not started as the measurement requires; nothing more is sent."""


def ask(http: httpx.Client, q: Question) -> dict[str, Any]:
    """One question through POST /api/v1/ask, timed on the client clock."""
    body = {"question": q.question, "language": q.language}
    t0 = time.perf_counter()
    with http.stream("POST", "/api/v1/ask", json=body) as resp:
        resp.raise_for_status()
        events = list(read_events(resp.iter_lines(), time.perf_counter, t0))
    return {"id": q.id, "category": q.category, "language": q.language,
            **summarize_events(events)}  # fmt: skip


def check(record: dict[str, Any], log_file: Path, since: datetime) -> None:
    """Stop when the server runs with a cache on or has reached its budget."""
    if record["error"] and BUDGET_MESSAGE in record["error"]:
        raise SetupError("the server reached its budget (LLM_BUDGET_USD)")
    if record["cache"] not in (None, "off"):
        raise SetupError(f"answer cache is {record['cache']}: start with CACHE_ENABLED=false")
    if llm_calls(log_file, since)["statuses"].get("cached"):
        raise SetupError("an LLM response came from the cache: start with API_LLM_CACHE=false")


def pair_runs(http: httpx.Client, questions: list[Question]) -> list[dict[str, Any]]:
    """Two questions sent at the same time, per pair; "first" is the one answered first."""
    out = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        for a, b in zip(questions[::2], questions[1::2], strict=True):
            done = list(pool.map(lambda q: ask(http, q), [a, b]))
            done.sort(key=lambda r: r["total"] if r["total"] is not None else float("inf"))
            out.append({"first": done[0], "second": done[1]})
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Live latency through the API")
    add_split_argument(parser)
    parser.add_argument("--url", default="http://127.0.0.1:8000", help="the running API")
    parser.add_argument("--pairs", type=int, default=3,
                        help="pairs of questions sent at the same time (default 3)")  # fmt: skip
    args = parser.parse_args()
    settings = get_settings()
    questions = [q for q in load(settings.data_dir / "golden_set" / "questions.yaml")
                 if q.split == args.split]  # fmt: skip
    since = datetime.now(UTC).replace(microsecond=0)

    with httpx.Client(base_url=args.url, timeout=CLIENT_TIMEOUT_S) as http:
        try:
            health = http.get("/api/v1/health")
        except httpx.HTTPError as e:
            print(f"no API at {args.url} ({type(e).__name__}): start uvicorn first")
            return 1
        if health.status_code != 200:
            print(f"/api/v1/health answered {health.status_code}: {health.text}")
            return 1
        records: list[dict[str, Any]] = []
        pairs: list[dict[str, Any]] = []
        try:
            for i, q in enumerate(questions, 1):
                r = ask(http, q)
                records.append(r)
                print(f"{i:>2}/{len(questions)} {q.id:<14} {r['outcome']:<8} "
                      f"first status {r['first_status']} ms, total {r['total']} ms")  # fmt: skip
                check(r, settings.llm_log_file, since)
            answered = {r["id"] for r in records if r["outcome"] == "answered"}
            pair_questions = [q for q in questions if q.id in answered][: 2 * args.pairs]
            pairs = pair_runs(http, pair_questions)
        except SetupError as e:
            print(f"stopped: {e}")
            return 1

    by = {o: [r for r in records if r["outcome"] == o] for o in ("answered", "refused")}
    result: dict[str, Any] = {
        "date": date.today().isoformat(),
        "name": f"api_latency_{args.split}",
        "setup": {
            "server": f"uvicorn, one process, {args.url}",
            "declared_env": {"CACHE_ENABLED": "false", "API_LLM_CACHE": "false",
                             "API_TRACING": "false (declared, not visible to the client)",
                             "LLM_BUDGET_USD": "0.05"},
            "hardware": "laptop CPU, no GPU",
            "generator_model": settings.generator_model,
            "reranker_int8": settings.reranker_int8,  # from the same .env as the server
            "torch_threads": settings.torch_threads,
            "client": "httpx, one question at a time, times from just before the request",
        },
        "questions": len(records),
        "outcomes": {o: sum(r["outcome"] == o for r in records)
                     for o in ("answered", "refused", "error")},
        "kpis": kpis(records),
        "overall": group_stats(records),
        "answered": group_stats(by["answered"]),
        "refused": group_stats(by["refused"]),
        "pairs": {
            "n": len(pairs),
            "first_status_ms": timing_stats([p[k]["first_status"] for p in pairs
                                      for k in ("first", "second")
                                      if p[k]["first_status"] is not None]),
            "first_total_ms": timing_stats([p["first"]["total"] for p in pairs]),
            "second_total_ms": timing_stats([p["second"]["total"] for p in pairs]),
            "per_pair": pairs,
        },
        "llm_calls": llm_calls(settings.llm_log_file, since),
        "per_question": records,
    }  # fmt: skip
    path = write_result(settings.results_dir, result)
    print(path)
    shown = ("outcomes", "kpis", "llm_calls")
    print(json.dumps({k: result[k] for k in shown}, indent=1))
    for t in CLIENT_TIMES:
        s = result["overall"]["client_ms"][t]
        print(f"{t:<16} median {s['median']:>9} ms  p95 {s['p95']:>9} ms  n {s['n']}")
    for k in ("first_total_ms", "second_total_ms"):
        print(f"pairs {k:<16} median {result['pairs'][k]['median']} ms")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
