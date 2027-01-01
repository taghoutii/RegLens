"""Embed the chunks of one strategy and load them into Qdrant.

Usage (repository root, virtual environment active, `docker compose up -d`):
    python scripts/index_corpus.py --sample 300      # time a stratified sample, print the
                                                     # full-run estimate, no Qdrant
    python scripts/index_corpus.py                   # main strategy: embed + load
    python scripts/index_corpus.py --record          # also write the result file to results/
    python scripts/index_corpus.py --strategy recursive
    python scripts/index_corpus.py --docs register emd2   # only these documents (CI gate)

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

With --docs only the chunks of those documents are embedded and loaded, for a small index
built from nothing (the CI retrieval gate). Both destructive steps are then skipped: stale
points are **not** deleted, because every other document would count as removed and be wiped
from the collection, and the shared vector cache is **not** rewritten, because it would lose
the vectors of every document left out. So it is safe to point at a real Qdrant, but it only
ever adds.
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
from reglens.evaluation.results import timing_stats, write_result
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
    parser.add_argument("--docs", nargs="+", metavar="DOC_ID",
                        help="index only these doc_ids; never deletes, never writes the "
                             "shared vector cache")  # fmt: skip
    parser.add_argument("--save-vectors", action="store_true",
                        help="with --docs, write the vector cache anyway. Only where the "
                             "cache holds nothing else (CI): it is rewritten with the "
                             "subset, so any other document's vectors in it are lost")  # fmt: skip
    args = parser.parse_args()
    logging.basicConfig(level=settings.log_level, format="%(levelname)-7s %(message)s")

    chunk_root = settings.processed_dir / "chunks"
    chunks = load_chunks(chunk_root / args.strategy)
    if not chunks:
        logger.error("no chunks for %s (run scripts/chunk_corpus.py)", args.strategy)
        return 1
    if args.docs:
        wanted = set(args.docs)
        missing = wanted - {c.doc_id for c in chunks}
        if missing:
            logger.error("no chunks for %s", ", ".join(sorted(missing)))
            return 1
        chunks = [c for c in chunks if c.doc_id in wanted]
        logger.info("subset: %d chunks from %s (nothing is deleted, the vector cache is "
                    "left alone)", len(chunks), ", ".join(sorted(wanted)))  # fmt: skip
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
    # A subset rewrites the cache with itself, dropping every other document's vectors, so
    # it is skipped unless --save-vectors says the cache holds nothing else.
    if not args.docs or args.save_vectors:
        store.save(chunks, meta)
    vectors = store.vectors(chunks)
    embed_wall = time.perf_counter() - t0

    client = QdrantClient(url=settings.qdrant_url, timeout=settings.qdrant_index_timeout_seconds)
    name = collection_name(settings.qdrant_collection_prefix, args.strategy)
    created = ensure_collection(client, name, dim=vectors.dense.shape[1])
    points = build_points(chunks, vectors)
    batch_seconds = upsert(client, name, points, settings.qdrant_upsert_batch)
    # With a subset every other document looks removed, so stale points are left in place.
    removed = 0 if args.docs else delete_stale(client, name, {c.chunk_id for c in chunks})
    count = client.count(name, exact=True).count
    logger.info("%s: %d points (%s, %d stale removed)", name, count,
                "created" if created else "updated", removed)  # fmt: skip
    if count != len(chunks) and not args.docs:
        logger.error("collection has %d points for %d chunks", count, len(chunks))
        return 1

    report = encode_report(stats)
    ms = [s * 1000 for s in batch_seconds]
    insertion = {"batch_size": settings.qdrant_upsert_batch, "batches": len(ms),
                 "median_ms": round(statistics.median(ms), 1),
                 "p95_ms": timing_stats(ms)["p95"],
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
