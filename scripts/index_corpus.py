"""Embed the chunks of one strategy and load them into Qdrant.

Usage (repository root, virtual environment active, `docker compose up -d`):
    python scripts/index_corpus.py --sample 300      # time a stratified sample, print the
                                                     # full-run estimate, no Qdrant
    python scripts/index_corpus.py                   # main strategy: embed + load
    python scripts/index_corpus.py --record          # also write the result file to results/
    python scripts/index_corpus.py --strategy recursive

Steps:
  1. read data/processed/chunks/<strategy>/*.jsonl and the threshold of that strategy in
     data/processed/chunks/run.json;
  2. embed "context + text" of every chunk with bge-m3 (dense + sparse); vectors already
     in data/cache/vectors/<strategy>.pt for the same model and text are reused, so only
     new or changed chunks are computed; the file is rewritten with the current chunks,
     their ids and the run.json threshold;
  3. load the points into the Qdrant collection <prefix>_<strategy> (created with its
     payload indexes if missing), upsert by chunk id, delete points of removed chunks;
  4. with --record, write embedding time, chunks per second and insertion time per batch
     to results/.
"""

import argparse
import json
import logging
import statistics
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any

import torch
from qdrant_client import QdrantClient

from reglens.config import get_settings
from reglens.evaluation.memory import peak_memory_mb
from reglens.evaluation.results import write_result
from reglens.ingestion.chunking import MAIN_STRATEGY, STRATEGIES, Chunk
from reglens.ingestion.embedding import (
    ChunkEncoder,
    ChunkVectorStore,
    EncodeStats,
    stratified_sample,
)
from reglens.retrieval.index import (
    build_points,
    collection_name,
    delete_stale,
    ensure_collection,
    upsert,
)

logger = logging.getLogger("index_corpus")

SAMPLE_SEED = 42


def load_chunks(folder: Path) -> list[Chunk]:
    chunks = []
    for path in sorted(folder.glob("*.jsonl")):
        with path.open(encoding="utf-8") as fh:
            chunks += [Chunk.model_validate_json(line) for line in fh if line.strip()]
    return chunks


def percentile(values: list[float], q: int) -> float:
    if len(values) < 2:
        return values[0] if values else 0.0
    return statistics.quantiles(values, n=100, method="inclusive")[q - 1]


def encode_report(stats: EncodeStats) -> dict[str, Any]:
    rate = stats.computed / stats.seconds if stats.seconds else None
    return {
        "computed": stats.computed,
        "reused": stats.reused,
        "tokens_computed": stats.tokens,
        "truncated": stats.truncated,
        "batches": len(stats.batches),
        "embed_seconds": round(stats.seconds, 1),
        "chunks_per_second": round(rate, 2) if rate else None,
        "tokens_per_second": round(stats.tokens / stats.seconds, 1) if stats.seconds else None,
    }


def main() -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--strategy", choices=STRATEGIES, default=MAIN_STRATEGY)
    parser.add_argument(
        "--sample",
        type=int,
        metavar="N",
        help="only time a stratified sample of N chunks and estimate the rest",
    )
    parser.add_argument("--record", action="store_true", help="write the run to results/")
    args = parser.parse_args()
    logging.basicConfig(level=settings.log_level, format="%(levelname)-7s %(message)s")

    chunk_root = settings.processed_dir / "chunks"
    chunks = load_chunks(chunk_root / args.strategy)
    if not chunks:
        logger.error("no chunks for %s (run scripts/chunk_corpus.py)", args.strategy)
        return 1
    run = json.loads((chunk_root / "run.json").read_text(encoding="utf-8"))
    threshold = run["strategies"][args.strategy]["threshold"]
    logger.info("%d chunks (%s, threshold %s)", len(chunks), args.strategy, threshold)

    store = ChunkVectorStore(settings.vectors_dir, args.strategy, settings.embedding_model)
    if store.meta and store.meta.get("threshold") != threshold:
        logger.info("vectors on disk come from threshold %s: only unchanged texts are reused",
                    store.meta.get("threshold"))  # fmt: skip
    logger.info("chunk vectors on disk: %d", store.loaded)
    encoder = ChunkEncoder(settings.embedding_model, max_length=settings.embedding_max_length,
                           token_budget=settings.embedding_token_budget)  # fmt: skip
    meta = {"strategy": args.strategy, "threshold": threshold, "chunks_date":
            run["strategies"][args.strategy]["date"], "max_length": settings.embedding_max_length,
            "date": date.today().isoformat()}  # fmt: skip

    if args.sample:
        sample = stratified_sample(chunks, args.sample, SAMPLE_SEED)
        stats = encoder.fill(store, sample)
        done = [c for c in chunks if store.get(c.embedding_text()) is not None]
        store.save(done, meta)  # sample vectors are kept: the full run reuses them
        left = [c.embedding_text() for c in chunks if store.get(c.embedding_text()) is None]
        left_tokens = sum(min(n, settings.embedding_max_length) for n in encoder.count(left))
        if not stats.seconds:
            print("sample already embedded; nothing timed")
            return 0
        per_token = stats.seconds / stats.tokens
        print(
            f"sample: {stats.computed} chunks, {stats.tokens} tokens, {stats.seconds:.0f} s "
            f"({stats.computed / stats.seconds:.2f} chunks/s, "
            f"{stats.tokens / stats.seconds:.0f} tokens/s); "
            f"model load {encoder.load_seconds:.0f} s"
        )
        print(
            f"left: {len(left)} chunks, {left_tokens} tokens -> estimate "
            f"{per_token * left_tokens / 60:.0f} min (tokens) / "
            f"{len(left) / (stats.computed / stats.seconds) / 60:.0f} min (chunks)"
        )
        print(f"peak memory {peak_memory_mb():.0f} MB")
        return 0

    t0 = time.perf_counter()
    stats = encoder.fill(store, chunks)
    store.save(chunks, meta)
    vectors = store.vectors(chunks)
    embed_wall = time.perf_counter() - t0

    client = QdrantClient(url=settings.qdrant_url, timeout=60)
    name = collection_name(settings.qdrant_collection_prefix, args.strategy)
    created = ensure_collection(client, name, dim=vectors.dense.shape[1])
    points = build_points(chunks, vectors)
    batch_seconds = upsert(client, name, points, settings.qdrant_upsert_batch)
    removed = delete_stale(client, name, {c.chunk_id for c in chunks})
    count = client.count(name, exact=True).count
    logger.info("%s: %d points (%s, %d stale removed)", name, count,
                "created" if created else "updated", removed)  # fmt: skip
    if count != len(chunks):
        logger.error("collection has %d points for %d chunks", count, len(chunks))
        return 1

    report = encode_report(stats)
    ms = [s * 1000 for s in batch_seconds]
    insertion = {"batch_size": settings.qdrant_upsert_batch, "batches": len(ms),
                 "median_ms": round(statistics.median(ms), 1),
                 "p95_ms": round(percentile(ms, 95), 1),
                 "total_seconds": round(sum(batch_seconds), 1)}  # fmt: skip
    print(json.dumps({"embedding": report, "insertion": insertion}, indent=2))
    if args.record:
        sparse_sizes = [len(s) for s in vectors.sparse]
        result = {
            "date": date.today().isoformat(),
            "name": f"indexing_{args.strategy}",
            "config": {
                "model": settings.embedding_model,
                "dense_dim": vectors.dense.shape[1],
                "max_length": settings.embedding_max_length,
                "token_budget": settings.embedding_token_budget,
                "device": "cpu",
                "threads": torch.get_num_threads(),
                "chunks_threshold": threshold,
                "collection": name,
            },
            "chunks": len(chunks),
            "embedding": report,
            "model_load_seconds": round(encoder.load_seconds, 1),
            "embed_wall_seconds": round(embed_wall, 1),
            "sparse_terms_per_chunk": {
                "median": statistics.median(sparse_sizes),
                "max": max(sparse_sizes),
            },
            "insertion": insertion,
            "points": count,
            "peak_memory_mb": peak_memory_mb(),
        }
        logger.info("result written to %s", write_result(settings.results_dir, result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
