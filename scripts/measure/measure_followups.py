"""Measure retrieval for follow-up questions (CONV-04).

Usage (repository root, virtual environment active, `docker compose up -d`):
    python scripts/measure/measure_followups.py
    python scripts/measure/measure_followups.py --options raw concat   # a subset
    python scripts/measure/measure_followups.py --limit 4              # a quick check

Decision C2 in docs/design_conversation_history.md has to be settled by measurement, not by
taste. This script runs the 26 follow-up turns of data/golden_set/followups.yaml through
retrieval four ways and reports what each one finds:

  raw          the follow-up exactly as the user typed it ("And to the data subject?").
               The floor: what happens today, with no conversation handling at all.
  concat       the immediately previous question + the follow-up. The option C2 chooses.
  concat_all   every previous question of the thread + the follow-up. Says whether more
               context helps or only adds noise; for two-turn threads it equals `concat`.
  rewrite      the follow-up rewritten into a standalone question by one short LLM call
               (reglens/generation/rewrite.py). The option C2 now chooses. **The only
               option that spends money**: one call per follow-up turn, about $0.0001 each,
               so a full run costs well under a cent. Left out of --options by default so
               the free comparison can be re-run without spending anything.
  standalone   the self-contained question the follow-up means, from the golden set.
               The ceiling: what a perfect LLM rewrite would retrieve. Written from the
               evidence when the set was built, so it is an upper bound `rewrite` will not
               reach, not a forecast.

The gap between `concat` and `standalone` is the decision: close means the rewrite of C-c
is not worth an extra LLM call per question (and its pull on the DOC-04 spend cap), wide
means it is.

**No LLM call and no spend.** Only the retriever and the source selection run; the
generator is never reached. Qdrant must be up and the collection indexed.

Reported per option: Recall@5, Recall@10 and MRR@10 over the reranked hits, and source
recall — the share of the evidence among the five sources the generator would actually
receive, which is the number that decides whether the answer can be right. Each is given
overall, per category, and excluding `subject_change`: that category is the known failure
mode of `concat` (it keeps a subject the user has just abandoned), so leaving it inside a
single average would hide the one case the chosen option is expected to lose.

`choose_sources` is given the same text as the retriever, not the raw follow-up, so pinned
ids and named records are found the same way the retrieval text found them. CONV-05 has to
mirror that, or the measured numbers will not describe the implementation.

Writes results/<date>_followups.json.
"""

import argparse
import asyncio
import json
import logging
import statistics
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from reglens.config import Settings, get_settings
from reglens.corpus.sources import load_corpus
from reglens.evaluation.results import write_result
from reglens.evaluation.retrieval_metrics import Evidence, recall_at, reciprocal_rank, summarize
from reglens.generation.answer import IncidentLinks, choose_sources, citation_acts
from reglens.generation.openrouter import OpenRouterClient, client_from_settings
from reglens.generation.rewrite import standalone
from reglens.ingestion.chunking import MAIN_STRATEGY, Chunk
from reglens.retrieval.retriever import Retriever
from reglens.retrieval.search import Hit

logger = logging.getLogger("measure_followups")

OPTIONS = ("raw", "concat", "concat_all", "rewrite", "standalone")
# Everything but `rewrite` is free and offline: no LLM call, no key needed.
FREE_OPTIONS = tuple(o for o in OPTIONS if o != "rewrite")
K = 20
# The category whose follow-ups abandon the previous subject: `concat` is expected to do
# worse on these than `raw`, because the stale subject pollutes the search.
SUBJECT_CHANGE = "subject_change"


def labels(processed: Path, strategy: str) -> set[Evidence]:
    """(doc_id, parent_id) of every chunk of a strategy, to check the set against."""
    known = set()
    for f in (processed / "chunks" / strategy).glob("*.jsonl"):
        for line in f.open(encoding="utf-8"):
            chunk = Chunk.model_validate_json(line)
            known.add((chunk.doc_id, chunk.parent_id))
    return known


def load_threads(path: Path) -> list[dict[str, Any]]:
    """The follow-up set, checked: every thread has at least two turns, every turn after
    the first is marked and carries a standalone form."""
    threads: list[dict[str, Any]] = yaml.safe_load(path.read_text(encoding="utf-8"))["threads"]
    problems = []
    for t in threads:
        if len(t["turns"]) < 2:
            problems.append(f"{t['id']}: a thread needs at least two turns")
        for i, turn in enumerate(t["turns"]):
            if i and not (turn.get("follow_up") and turn.get("standalone")):
                problems.append(f"{t['id']}: turn {i + 1} needs follow_up and standalone")
            if not i and turn.get("follow_up"):
                problems.append(f"{t['id']}: the first turn cannot be a follow-up")
    if problems:
        raise ValueError("follow-up set invalid:\n  " + "\n  ".join(problems))
    return threads


def plain_query(option: str, turns: list[dict[str, Any]], i: int) -> str:
    """The text given to the retriever for turn `i` under one option.

    Only questions are joined, never prior answers: an answer is long, already masked, and
    would dominate the vector. For a third turn, `concat` deliberately uses the previous
    question even though that question was itself a follow-up — that is what a client
    holding the thread would send.
    """
    turn = turns[i]
    if option == "raw":
        return str(turn["question"])
    if option == "standalone":
        return str(turn["standalone"])
    if option == "concat":
        return f"{turns[i - 1]['question']} {turn['question']}"
    if option == "concat_all":
        return " ".join(str(t["question"]) for t in turns[: i + 1])
    raise ValueError(f"unknown option {option}")


async def query(option: str, turns: list[dict[str, Any]], i: int,
                llm: OpenRouterClient | None, settings: Settings) -> str:  # fmt: skip
    """The retrieval text for turn `i`. Only `rewrite` makes a call."""
    if option != "rewrite":
        return plain_query(option, turns, i)
    assert llm is not None  # noqa: S101 - built whenever `rewrite` is asked for
    history = [(str(t["question"]), str(t.get("answer", ""))) for t in turns[:i]]
    text, _ = await standalone(str(turns[i]["question"]), history, llm,
                               model=settings.generator_model,
                               providers=settings.generator_providers,
                               temperature=settings.llm_temperature)  # fmt: skip
    return text


def items(hits: list[Hit]) -> list[Evidence]:
    return [(str(h.payload["doc_id"]), h.parent_id) for h in hits]


def metrics(ranked: list[Evidence], evidence: set[Evidence]) -> dict[str, float]:
    """Recall@20 is left out: the reranked list is the pool itself, so it would repeat
    Recall@10 (same reasoning as scripts/eval_retrieval.py)."""
    return {
        "recall@5": recall_at(ranked, evidence, 5),
        "recall@10": recall_at(ranked, evidence, 10),
        "mrr@10": reciprocal_rank(ranked, evidence, 10),
    }


def means(rows: list[dict[str, float]]) -> dict[str, float]:
    return summarize(rows) | {"n": len(rows)}


def without_subject_change(by_cat: dict[str, list[float]]) -> list[float]:
    """Every value except the subject_change category (and the "all" bucket, which would
    count everything twice)."""
    return [v for cat, vs in by_cat.items() if cat not in ("all", SUBJECT_CHANGE) for v in vs]


def report(rows: dict[str, dict[str, list[dict[str, float]]]],
           sources: dict[str, dict[str, list[float]]]) -> dict[str, Any]:  # fmt: skip
    """Per option: overall, per category, and without the subject_change threads."""
    out: dict[str, Any] = {}
    for option, by_cat in rows.items():
        groups = {cat: means(r) for cat, r in sorted(by_cat.items()) if cat != "all"}
        kept = [r for cat, rs in by_cat.items() if cat not in ("all", SUBJECT_CHANGE) for r in rs]
        src = sources[option]
        out[option] = {
            "all": means(by_cat["all"]),
            "excluding_subject_change": means(kept),
            "per_category": groups,
            "source_recall": {
                "all": round(statistics.mean(src["all"]), 4),
                "excluding_subject_change": round(statistics.mean(without_subject_change(src)), 4),
                "per_category": {
                    cat: round(statistics.mean(v), 4)
                    for cat, v in sorted(src.items())
                    if cat != "all"
                },
            },
        }
    return out


async def main() -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--options", nargs="+", choices=OPTIONS, default=list(FREE_OPTIONS),
                        help="default: everything except `rewrite`, which costs money")  # fmt: skip
    parser.add_argument("--limit", type=int, default=0, help="first N threads only")
    args = parser.parse_args()
    logging.basicConfig(level=settings.log_level, format="%(levelname)-7s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    path = settings.data_dir / "golden_set" / "followups.yaml"
    threads = load_threads(path)
    if args.limit:
        threads = threads[: args.limit]
    known = labels(settings.processed_dir, MAIN_STRATEGY)
    missing = [(t["id"], e["parent_id"]) for t in threads for turn in t["turns"]
               for e in turn["evidence"] if (e["doc_id"], e["parent_id"]) not in known]  # fmt: skip
    if missing:
        logger.error("evidence not in the corpus: %s", missing)
        return 1

    # Only built when `rewrite` is asked for, so a run without it needs no API key and
    # cannot spend anything.
    llm = client_from_settings(run="followups") if "rewrite" in args.options else None
    retriever = Retriever(settings, rerank=True)
    links = IncidentLinks(
        settings.incident_rule_major,
        settings.incident_rule_non_major,
        settings.incident_policy_topic,
        settings.incident_policy_section,
    )
    acts = (citation_acts(load_corpus(settings.sources_file))
            if settings.follow_citations else None)  # fmt: skip

    rows: dict[str, dict[str, list[dict[str, float]]]] = {
        o: defaultdict(list) for o in args.options
    }
    srcs: dict[str, dict[str, list[float]]] = {o: defaultdict(list) for o in args.options}
    per_turn: list[dict[str, Any]] = []
    total = sum(len(t["turns"]) - 1 for t in threads)
    done = 0

    for thread in threads:
        turns = thread["turns"]
        category, language = thread["category"], thread["language"]
        for i in range(1, len(turns)):
            done += 1
            evidence = {(e["doc_id"], e["parent_id"]) for e in turns[i]["evidence"]}
            record: dict[str, Any] = {
                "thread": thread["id"], "turn": i + 1, "category": category,
                "language": language, "question": turns[i]["question"],
            }  # fmt: skip
            for option in args.options:
                text = await query(option, turns, i, llm, settings)
                result = retriever.search(text, mode="hybrid", k=K, rerank=True)
                m = metrics(items(result.hits), evidence)
                rows[option][category].append(m)
                rows[option]["all"].append(m)
                chosen = choose_sources(
                    text, language, result.hits, qdrant=retriever.client,
                    collection=retriever.collection, budget=settings.context_budget_tokens,
                    count=lambda t: retriever.encoder.count([t])[0],
                    n_sources=settings.answer_top_k, per_doc=settings.answer_max_per_doc,
                    links=links, acts=acts, vector=result.vector,
                )  # fmt: skip
                received = {(s.doc_id, s.parent_id) for s in chosen}
                recall = len(evidence & received) / len(evidence)
                srcs[option][category].append(recall)
                srcs[option]["all"].append(recall)
                record[option] = {"query": text, "source_recall": round(recall, 3),
                                  **{k: round(v, 3) for k, v in m.items()}}  # fmt: skip
            per_turn.append(record)
            logger.info("%2d/%d %s turn %d  %s", done, total, thread["id"], i + 1,
                        "  ".join(f"{o} R@5 {record[o]['recall@5']:.2f}"
                                  for o in args.options))  # fmt: skip

    cost = (
        {
            "calls": llm.usage.calls,
            "cached_calls": llm.usage.cached,
            "usd": round(llm.usage.cost_usd, 6),
        }
        if llm is not None
        else {"calls": 0, "usd": 0.0}
    )
    if llm is not None:
        await llm.aclose()

    results = report(rows, srcs)
    print(f"\n{'option':<12} {'group':<26} {'n':>3} {'R@5':>6} {'R@10':>6} "
          f"{'MRR@10':>7} {'src':>6}")  # fmt: skip
    for option in args.options:
        r = results[option]
        for group in ("all", "excluding_subject_change"):
            m = r[group]
            src = r["source_recall"][group]
            print(f"{option:<12} {group:<26} {m['n']:>3} {m['recall@5']:>6.3f} "
                  f"{m['recall@10']:>6.3f} {m['mrr@10']:>7.3f} {src:>6.3f}")  # fmt: skip
        for cat, m in r["per_category"].items():
            src = r["source_recall"]["per_category"][cat]
            print(f"{'':<12} {'  ' + cat:<26} {m['n']:>3} {m['recall@5']:>6.3f} "
                  f"{m['recall@10']:>6.3f} {m['mrr@10']:>7.3f} {src:>6.3f}")  # fmt: skip

    if {"concat", "standalone"} <= set(args.options):
        gap = (results["standalone"]["source_recall"]["excluding_subject_change"]
               - results["concat"]["source_recall"]["excluding_subject_change"])  # fmt: skip
        print(f"\nceiling gap (standalone - concat, source recall, excluding "
              f"subject_change): {gap:+.3f}")  # fmt: skip

    if cost["calls"]:
        print(f"\nrewrite: {cost['calls']} calls "
              f"({cost.get('cached_calls', 0)} from cache), ${cost['usd']:.6f}")  # fmt: skip

    path_out = write_result(settings.results_dir, {
        "date": date.today().isoformat(), "name": "followups",
        "config": {"options": args.options, "threads": len(threads), "follow_up_turns": total,
                   "golden_set": str(path), "strategy": MAIN_STRATEGY,
                   "embedding_model": settings.embedding_model,
                   "reranker_model": settings.reranker_model,
                   "reranker_int8": settings.reranker_int8,
                   "candidates": settings.search_candidates, "rrf_k": settings.rrf_k,
                   "answer_top_k": settings.answer_top_k,
                   "generator_model": settings.generator_model if llm else None},
        "cost": cost,
        "metrics": results,
        "per_turn": per_turn,
    })  # fmt: skip
    logger.info("result written to %s", path_out)
    print(json.dumps({"file": str(path_out)}))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
