"""Evaluate retrieval on the golden set: dense, hybrid, hybrid + rerank.

Usage (repository root, virtual environment active, `docker compose up -d`):
    python scripts/eval_retrieval.py                 # dev questions
    python scripts/eval_retrieval.py --split test
    python scripts/eval_retrieval.py --strategy recursive   # a baseline, in its own
                                                            # collection reglens_recursive
    python scripts/eval_retrieval.py --pool 10    # rerank pool of 10 instead of 20
    python scripts/eval_retrieval.py --sparse-only   # lexical baseline: bge-m3 sparse
                                                     # search alone, no reranker

For every question with evidence: Recall@5, @10, @20 and MRR@10 for each configuration,
per category and overall (see reglens/evaluation/retrieval_metrics.py). Out-of-corpus
questions are left out of those means; their best reranker score is reported apart,
next to the best score of the questions with evidence (information only: no score
threshold decides a refusal). Hybrid = dense top-20 + sparse top-20 fused with RRF; the reranker
reorders a pool of at most 20 (pinned ids, general and regulation-only hybrid hits; see
reglens/retrieval/retriever.py); its Recall@20 is not reported (the list is the pool
itself, so it would repeat Recall@10). Source recall: share of
the evidence among the sources the generator would receive (same selection, no LLM call).
Writes results/<date>_retrieval_<split>.json (main strategy, pool of 20); an alternative
configuration writes to results/ablations/: <date>_retrieval_<split>_<strategy>.json
(another strategy), with the suffix _pool10 for a pool of 10 and _sparse for the lexical
baseline (bge-m3 sparse vectors alone: learned lexical weights, in place of BM25; no
reranker, so no source recall or reranker scores). The golden set is checked
against the main strategy's chunks. Every strategy is scored by chunk label
(parent_id), which also drives citations and parent expansion; evidence with no chunk
labelled with it in a baseline counts as not found and is listed in the result file.
"""

import argparse
import json
import logging
import statistics
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

from reglens.config import get_settings
from reglens.corpus.sources import load_corpus
from reglens.evaluation.golden_set import load, validate
from reglens.evaluation.results import add_split_argument, write_result
from reglens.evaluation.retrieval_metrics import (
    Evidence,
    recall_at,
    reciprocal_rank,
    result_name,
    summarize,
)
from reglens.generation.answer import IncidentLinks, choose_sources, citation_acts
from reglens.ingestion.chunking import MAIN_STRATEGY, STRATEGIES, Chunk
from reglens.retrieval.retriever import Retriever
from reglens.retrieval.search import Hit

logger = logging.getLogger("eval_retrieval")
CONFIGS = ("dense", "hybrid", "hybrid_rerank")
K = 20
# Rerank pool sizes compared by --pool (measurement only). 20 = the configured pool
# (12 general hits, pinned ids included, at most 4 pinned; 8 regulation-only hits).
# 10 = the same structure halved: 6 general, at most 2 pinned, 4 regulation-only.
POOL_10 = {"rerank_general": 6, "rerank_regulation": 4, "rerank_max_pinned": 2}


def labels(processed: Path, strategy: str) -> set[Evidence]:
    """(doc_id, parent_id) of every chunk of a strategy."""
    known = set()
    for f in (processed / "chunks" / strategy).glob("*.jsonl"):
        for line in f.open(encoding="utf-8"):
            chunk = Chunk.model_validate_json(line)
            known.add((chunk.doc_id, chunk.parent_id))
    return known


def items(hits: list[Hit]) -> list[Evidence]:
    return [(str(h.payload["doc_id"]), h.parent_id) for h in hits]


def metrics(ranked: list[Evidence], evidence: set[Evidence], *,
            recall_20: bool = True) -> dict[str, float]:  # fmt: skip
    """Recall@20 only where the list is longer than the reranked pool (dense, hybrid): for
    the reranked list (the pool of 20 itself) it would repeat Recall@10."""
    out = {"recall@5": recall_at(ranked, evidence, 5),
           "recall@10": recall_at(ranked, evidence, 10)}  # fmt: skip
    if recall_20:
        out["recall@20"] = recall_at(ranked, evidence, 20)
    return out | {"mrr@10": reciprocal_rank(ranked, evidence, 10)}


def main() -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    add_split_argument(parser)
    parser.add_argument("--strategy", choices=STRATEGIES, default=MAIN_STRATEGY)
    parser.add_argument("--pool", type=int, choices=[10, 20], default=20)
    parser.add_argument("--sparse-only", action="store_true",
                        help="lexical baseline: sparse search alone, no reranker")  # fmt: skip
    parser.add_argument("--docs", nargs="+", metavar="DOC_ID",
                        help="only questions whose evidence is entirely in these documents "
                             "(for an index built from a subset)")  # fmt: skip
    parser.add_argument("--no-rerank", action="store_true",
                        help="dense and hybrid only: does not load the reranker")  # fmt: skip
    parser.add_argument("--floor", type=float, metavar="R@5",
                        help="exit 1 below this Recall@5 on the last config (CI gate)")  # fmt: skip
    args = parser.parse_args()
    if args.sparse_only and args.no_rerank:
        parser.error("--sparse-only already excludes the reranker")
    configs: tuple[str, ...] = ("sparse",) if args.sparse_only else CONFIGS
    if args.no_rerank:
        configs = tuple(c for c in CONFIGS if c != "hybrid_rerank")
    if args.pool == 10:
        settings = settings.model_copy(update=POOL_10)
    name = result_name(args.split, args.strategy) + ("" if args.pool == 20 else "_pool10")
    name += "_sparse" if args.sparse_only else ""
    # a baseline (strategy, pool or sparse only) is an alternative configuration: ablations/
    ablation = args.strategy != MAIN_STRATEGY or args.pool != 20 or args.sparse_only
    out_dir = settings.ablations_dir if ablation else settings.results_dir
    logging.basicConfig(level=settings.log_level, format="%(levelname)-7s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    path = settings.data_dir / "golden_set" / "questions.yaml"
    questions = [q for q in load(path) if q.split == args.split]
    if args.docs:
        # Only what the subset can answer: a question whose evidence is partly outside the
        # indexed documents would score a miss that says nothing about retrieval.
        wanted = set(args.docs)
        questions = [q for q in questions
                     if q.evidence and {e.doc_id for e in q.evidence} <= wanted]  # fmt: skip
        logger.info("subset: %d %s questions answerable from %s", len(questions), args.split,
                    ", ".join(sorted(wanted)))  # fmt: skip
    if not questions:  # nothing to evaluate: stop before loading any model
        logger.error("no %s questions in %s", args.split, path)
        return 1
    problems = validate(questions, labels(settings.processed_dir, MAIN_STRATEGY))
    if problems:
        logger.error("golden set invalid:\n  %s", "\n  ".join(problems))
        return 1
    # A baseline is scored by label, like the main strategy. Evidence whose unit carries
    # no chunk label in this strategy (its text sits in a chunk labelled with a
    # neighbouring unit) cannot be found: it counts as not found, and is listed.
    own = labels(settings.processed_dir, args.strategy)
    unlabelled = [{"id": q.id, "doc_id": e.doc_id, "parent_id": e.parent_id}
                  for q in questions for e in q.evidence
                  if (e.doc_id, e.parent_id) not in own]  # fmt: skip
    for u in unlabelled:
        logger.warning("%s: no %s chunk labelled %s (counted as not found)",
                       u["id"], args.strategy, u["parent_id"])  # fmt: skip

    rerank = not (args.sparse_only or args.no_rerank)
    retriever = Retriever(settings, rerank=rerank, strategy=args.strategy)
    rows: dict[str, dict[str, list[dict[str, float]]]] = {c: defaultdict(list) for c in configs}
    per_question: list[dict[str, Any]] = []
    source_rows: dict[str, list[float]] = defaultdict(list)
    links = IncidentLinks(
        settings.incident_rule_major,
        settings.incident_rule_non_major,
        settings.incident_policy_topic,
        settings.incident_policy_section,
    )
    acts = (citation_acts(load_corpus(settings.sources_file))
            if settings.follow_citations else None)  # fmt: skip
    for i, q in enumerate(questions, 1):
        if args.sparse_only:
            sparse = retriever.search(q.question, mode="sparse", k=K)
            record_sparse: dict[str, Any] = {"id": q.id, "category": q.category,
                                             "language": q.language}  # fmt: skip
            evidence = {(e.doc_id, e.parent_id) for e in q.evidence}
            if evidence:
                m = metrics(items(sparse.hits), evidence, recall_20=True)
                rows["sparse"][q.category].append(m)
                rows["sparse"]["all"].append(m)
                record_sparse["sparse"] = {k: round(v, 3) for k, v in m.items()}
            per_question.append(record_sparse)
            logger.info("%2d/%d %s", i, len(questions), q.id)
            continue
        dense = retriever.search(q.question, mode="dense", k=K)
        hybrid = retriever.search(q.question, mode="hybrid", k=K, rerank=rerank)
        # Without the reranker `search` returns early: `hits` is the fused list itself and
        # `hybrid` is None, so there is no reranked list and no rerank score to report.
        plain = (hybrid.hybrid or []) if rerank else hybrid.hits
        lists = {"dense": items(dense.hits), "hybrid": items(plain[:K])}
        if rerank:
            lists["hybrid_rerank"] = items(hybrid.hits)
        record: dict[str, Any] = {
            "id": q.id,
            "category": q.category,
            "language": q.language,
            "pinned": hybrid.pinned,
            "candidates": len(hybrid.before_rerank or []),
        }
        if rerank:
            record["top_rerank_score"] = round(hybrid.hits[0].score, 4)
            record["top5_rerank"] = [p for _, p in lists["hybrid_rerank"][:5]]
        if q.evidence:
            evidence = {(e.doc_id, e.parent_id) for e in q.evidence}
            for config, ranked in lists.items():
                m = metrics(ranked, evidence, recall_20=config != "hybrid_rerank")
                rows[config][q.category].append(m)
                rows[config]["all"].append(m)
                record[config] = {k: round(v, 3) for k, v in m.items()}
        # The 5 sources the generator would receive (same selection, no LLM call). It
        # selects from the reranked list, so there is nothing to measure without it.
        if q.evidence and rerank:
            sources = choose_sources(q.question, q.language, hybrid.hits,
                                     qdrant=retriever.client, collection=retriever.collection,
                                     budget=settings.context_budget_tokens,
                                     count=lambda text: retriever.encoder.count([text])[0],
                                     n_sources=settings.answer_top_k,
                                     per_doc=settings.answer_max_per_doc, links=links,
                                     acts=acts, vector=hybrid.vector)  # fmt: skip
            received = {(s.doc_id, s.parent_id) for s in sources}
            record["source_recall"] = round(len(evidence & received) / len(evidence), 3)
            source_rows[q.category].append(record["source_recall"])
            source_rows["all"].append(record["source_recall"])
        per_question.append(record)
        if rerank:
            logger.info("%2d/%d %s top rerank %.3f", i, len(questions), q.id,
                        record["top_rerank_score"])  # fmt: skip
        else:
            logger.info("%2d/%d %s", i, len(questions), q.id)

    results = {c: {cat: summarize(r) | {"n": len(r)} for cat, r in sorted(rows[c].items())}
               for c in configs}  # fmt: skip
    source_recall = {cat: {"score": round(statistics.mean(v), 4), "n": len(v)}
                     for cat, v in sorted(source_rows.items())}  # fmt: skip
    scored = [r for r in per_question if "top_rerank_score" in r]  # none when sparse only
    ooc = [r["top_rerank_score"] for r in scored if r["category"] == "out_of_corpus"]
    inc = [r["top_rerank_score"] for r in scored if r["category"] != "out_of_corpus"]
    out_of_corpus = {"top_rerank_scores": sorted(ooc), "in_corpus_min": min(inc, default=None),
                     "in_corpus_median": statistics.median(inc) if inc else None}  # fmt: skip

    print(
        f"\n{'config':<14} {'category':<18} {'n':>3} "
        f"{'R@5':>6} {'R@10':>6} {'R@20':>6} {'MRR@10':>7}"
    )
    for c in configs:
        for cat, m in results[c].items():
            r20 = f"{m['recall@20']:>6.3f}" if "recall@20" in m else f"{'-':>6}"
            print(f"{c:<14} {cat:<18} {m['n']:>3} {m['recall@5']:>6.3f} {m['recall@10']:>6.3f} "
                  f"{r20} {m['mrr@10']:>7.3f}")  # fmt: skip
    print("\nsource recall: " + ", ".join(f"{c} {m['score']:.3f}"
                                          for c, m in source_recall.items()))  # fmt: skip
    print(f"\nout-of-corpus top rerank scores: {out_of_corpus['top_rerank_scores']}; "
          f"in-corpus min {out_of_corpus['in_corpus_min']}, "
          f"median {out_of_corpus['in_corpus_median']}")  # fmt: skip

    path_out = write_result(out_dir, {
        "date": date.today().isoformat(), "name": name,
        "config": {"strategy": args.strategy, "sparse_only": args.sparse_only,
                   "embedding_model": settings.embedding_model,
                   "reranker_model": settings.reranker_model,
                   "reranker_int8": settings.reranker_int8,
                   "candidates": settings.search_candidates,
                   "rerank_pool": {"general": settings.rerank_general,
                                   "regulation": settings.rerank_regulation,
                                   "max_pinned": settings.rerank_max_pinned},
                   "rrf_k": settings.rrf_k, "reranker_max_length": settings.reranker_max_length,
                   "questions": len(questions), "golden_set": str(path)},
        "metrics": results, "source_recall": source_recall, "out_of_corpus": out_of_corpus,
        "unlabelled_evidence": unlabelled,
        "per_question": per_question,
    })  # fmt: skip
    logger.info("result written to %s", path_out)
    print(json.dumps({"file": str(path_out)}))

    if args.floor is not None:
        # "all" is the mean over every category, out-of-corpus questions included, which is
        # the row the KPI quotes; the last config is the best one asked for.
        best = configs[-1]
        got = results[best].get("all", {}).get("recall@5")
        if got is None:
            logger.error("no Recall@5 for %s: nothing to compare with the floor", best)
            return 1
        if got < args.floor:
            logger.error("FAIL %s Recall@5 %.3f is below the floor %.3f", best, got, args.floor)
            return 1
        logger.info("OK %s Recall@5 %.3f at or above the floor %.3f", best, got, args.floor)
    return 0


if __name__ == "__main__":
    sys.exit(main())
