"""Measure a cache hit end to end through the API (no LLM call, no retrieval model).

Usage (repository root, virtual environment active, `docker compose up -d` for Redis):
    python scripts/measure/measure_cache_hit.py

The API app (reglens/api/app.py) is served by uvicorn on 127.0.0.1 with the real PII
masker and the real Redis cache (a temporary key prefix, deleted at the end). The cache is
filled with the stored answers of the 112 golden questions (dev + test generation results,
passages included),
then each question is asked ROUNDS times over HTTP. A hit is answered right after masking,
so bge-m3, the reranker and the LLM are never loaded: the pipeline step raises if a
question ever reaches it. Questions in which the masker finds personal data are never
cached; they are counted and left out.

Reported, median and P95: the client time from the request to the last byte of the stream,
and the server's `done.latency_ms` (mask, cache_lookup, total). Writes
results/<date>_cache_hit_api.json.
"""

import asyncio
import json
import socket
import threading
import time
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from redis.asyncio import Redis

from reglens.api.app import create_app
from reglens.api.cache import ExactCache, ExactKey, StoredAnswer
from reglens.api.pii_guard import PiiGuard
from reglens.api.schemas import AskRequest, SourceItem
from reglens.api.service import AskService, Question
from reglens.config import get_settings
from reglens.evaluation.results import timing_stats, write_result
from reglens.generation.answer import EXCERPT, Answer, Prepared
from reglens.generation.pipeline import guard_aliases
from reglens.ingestion.pii import PiiMasker
from reglens.retrieval.retriever import Retrieval

# Measurement constants: the stored answers that fill the cache, the rounds per question,
# and the temporary key prefix (deleted at the end).
ANSWER_FILES = ["results/2026-12-15_generation_dev.json", "results/2026-12-15_generation_test.json"]
ROUNDS = 3
PREFIX = "reglens:cache-measure:"
KEY_VERSION = "measure"


def stored(record: dict[str, Any]) -> StoredAnswer:
    """The stored answer of a generation result, as the cache keeps it."""
    sources = []
    for i, (p, block) in enumerate(zip(record["sources"], record["contexts"], strict=True), 1):
        header, _, text = block.partition("\n")  # "[S1] DORA, Art. 19 (dora, en)", passage
        sources.append(SourceItem(label=f"S{i}", id=p, title=p, ref=p, text=text,
                                  excerpt=EXCERPT in header))  # fmt: skip
    refused_by = record["refused_by"] if record["refused_by"] in ("model", "guard") else None
    return StoredAnswer(text=record["answer"], sources=sources, refused_by=refused_by,
                        grounded=None if refused_by == "model" else refused_by is None,
                        pii_masked={})  # fmt: skip


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def main() -> int:
    settings = get_settings().model_copy(update={"cache_prefix": PREFIX, "api_tracing": False})
    aliases = guard_aliases(settings.sources_file)
    guard = PiiGuard(PiiMasker(settings), aliases)
    key = ExactKey(aliases, KEY_VERSION)
    records = []
    for f in ANSWER_FILES:
        records += json.loads(Path(f).read_text(encoding="utf-8"))["per_question"]

    def never(_: Any) -> Any:
        raise AssertionError("a cache hit reached the pipeline")

    async def no_llm(_: Prepared) -> Answer:
        raise AssertionError("a cache hit reached the LLM")

    def prepare(q: Question) -> tuple[Retrieval, Prepared]:
        return never(q)  # type: ignore[no-any-return]

    def new_cache() -> ExactCache:
        """A Redis client is bound to the event loop it first runs in: one per loop."""
        redis: Any = Redis.from_url(settings.redis_url, socket_timeout=2,
                                    socket_connect_timeout=2)  # fmt: skip
        return ExactCache(redis, settings, key)

    async def fill() -> list[dict[str, Any]]:
        cache, asked = new_cache(), []
        for r in records:
            text, counts = await guard.question(r["question"], r["language"])
            if counts:  # never cached by the API
                continue
            assert await cache.store(cache.key(text, r["language"]), text, stored(r))
            asked.append(r)
        await cache.aclose()
        return asked

    asked = asyncio.run(fill())
    service = AskService(prepare, no_llm, guard.question, lambda: True, settings,
                         cache=new_cache())  # fmt: skip
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(create_app(service), host="127.0.0.1", port=port,
                                           log_level="warning"))  # fmt: skip
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)

    client_ms: list[float] = []
    server_ms: dict[str, list[float]] = {"mask": [], "cache_lookup": [], "total": []}
    states: dict[str, int] = {}
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=30) as http:
        for _ in range(ROUNDS):
            for r in asked:
                body = AskRequest(question=r["question"], language=r["language"]).model_dump()
                t = time.perf_counter()
                with http.stream("POST", "/api/v1/ask", json=body) as resp:
                    text = "".join(resp.iter_text())
                client_ms.append((time.perf_counter() - t) * 1000)
                done = json.loads(text.split("event: done\ndata: ")[1].split("\n")[0])
                states[done["cache"]] = states.get(done["cache"], 0) + 1
                for k in server_ms:
                    server_ms[k].append(done["latency_ms"][k])
    server.should_exit = True
    thread.join(10)

    async def clean() -> None:
        redis = new_cache().redis
        async for k in redis.scan_iter(match=PREFIX + "*"):
            await redis.delete(k)
        await redis.aclose()

    asyncio.run(clean())
    guard.close()

    result = {
        "date": date.today().isoformat(),
        "name": "cache_hit_api",
        "setup": "uvicorn on 127.0.0.1, real PII masker and Redis, cache filled with the "
                 "stored golden answers and their passages; no retrieval model or LLM loaded",
        "answer_files": ANSWER_FILES,
        "questions": len(records),
        "questions_not_cached_masked": len(records) - len(asked),
        "rounds": ROUNDS,
        "states": states,
        "client_end_to_end_ms": timing_stats(client_ms, digits=2),
        "server_ms": {k: timing_stats(v, digits=2) for k, v in server_ms.items()},
    }  # fmt: skip
    path = write_result(settings.results_dir, result)
    print(path)
    shown = ("questions_not_cached_masked", "states", "client_end_to_end_ms", "server_ms")
    print(json.dumps({k: result[k] for k in shown}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
