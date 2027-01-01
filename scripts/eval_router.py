"""Measure the query router: does a question reach the right path, and never the wrong one.

Usage (repository root, virtual environment active):
    python scripts/eval_router.py                      # dev examples, measured on test
    python scripts/eval_router.py --floor 0.90         # CI: fail below that accuracy
    python scripts/eval_router.py --show-failures      # print what went where

No Qdrant and no LLM: the router is a dot product against route centroids, so this needs the
embedding model and nothing else.

Examples come from the **dev** half of the golden set, whose `category` is the route name,
plus the hand-written `examples` of data/golden_set/aggregation.yaml for the one kind of
question the golden set does not contain. Accuracy is measured on the **test** half, which
never contributes an example.

Two numbers, and the second matters more:

Gated in CI: `--max-false-aggregations 0` (the default) and `--min-aggregation-recall`.
Deliberately **not** `--floor`: six-way accuracy is 0.613 and every error is between routes
that take the same path, so gating on it would block merges over a distinction nothing acts
on. See docs/backlog_remaining.md, OPT-02/OPT-03.

  accuracy           - the right route on the test split. A wrong route among the six
                       retrieval kinds costs nothing today: they all take the path the
                       pipeline already takes, and the label is there for per-route handling.
  false aggregations - a question sent to the counting path that was not a counting question.
                       That one does harm: it would be answered with a tally it never asked
                       for. Measured on the test split and on the `traps` of
                       aggregation.yaml, which are questions like "how many hours does DORA
                       allow" - counting words, a number in a regulation, not a count of
                       records. The gate is zero, not a percentage.

Writes results/<date>_router_<split>.json.
"""

import argparse
import logging
import sys
import time
from collections import Counter
from datetime import date
from typing import Any

import yaml

from reglens.config import get_settings
from reglens.evaluation.golden_set import load as load_questions
from reglens.evaluation.results import add_split_argument, write_result
from reglens.ingestion.embedding import ChunkEncoder
from reglens.retrieval.router import AGGREGATION, Router, group_examples

logger = logging.getLogger("reglens.scripts.eval_router")


def main() -> int:  # noqa: C901 - one straight line of measurement, kept together
    parser = argparse.ArgumentParser(description=__doc__)
    add_split_argument(parser)
    # The other evaluation scripts default to dev, where tuning is allowed. This one cannot:
    # the dev questions ARE the examples that build the centroids, so measuring on dev scores
    # the router against its own training data and returns 1.000 whatever it does.
    parser.set_defaults(split="test")
    parser.add_argument("--floor", type=float, default=None,
                        help="exit 1 below this routing accuracy")  # fmt: skip
    parser.add_argument("--min-aggregation-recall", type=float, default=None,
                        help="exit 1 below this share of counting questions routed")  # fmt: skip
    parser.add_argument("--max-false-aggregations", type=int, default=0,
                        help="how many non-counting questions may reach counting")  # fmt: skip
    parser.add_argument("--show-failures", action="store_true")
    args = parser.parse_args()
    settings = get_settings()
    logging.basicConfig(level=settings.log_level, format="%(levelname)-7s %(message)s")

    golden = settings.data_dir / "golden_set" / "questions.yaml"
    extra_path = settings.data_dir / "golden_set" / "aggregation.yaml"
    questions = load_questions(golden)
    extra = yaml.safe_load(extra_path.read_text(encoding="utf-8"))

    dev = [q for q in questions if q.split == "dev"]
    measured = [q for q in questions if q.split == args.split]
    if not measured:
        logger.error("no questions in the %s split", args.split)
        return 1
    leaked = {q.id for q in measured} & {q.id for q in dev}
    if leaked:
        logger.error("%d of the %s questions are also examples: routing accuracy on them "
                     "measures nothing. Use --split test.", len(leaked), args.split)  # fmt: skip
        return 1

    examples = group_examples(((q.category, q.question) for q in dev),
                              {AGGREGATION: extra["examples"]})  # fmt: skip
    logger.info("examples per route: %s",
                ", ".join(f"{r} {len(t)}" for r, t in sorted(examples.items())))  # fmt: skip

    encoder = ChunkEncoder(settings.embedding_model, max_length=settings.embedding_max_length,
                           token_budget=settings.embedding_token_budget,
                           threads=settings.torch_threads)  # fmt: skip
    encoder.encode_query("warm-up")  # the first call is slow; keep it out of the timings

    def encode(text: str) -> list[float]:
        return encoder.encode_query(text)[0]

    router = Router.build(examples, encode=encode)

    took_ms: list[float] = []

    def decide(text: str) -> Any:
        """Embed, then time the decision alone.

        The embedding is deliberately outside the timing, and that is not a convenience: by
        the time a question reaches the router the pipeline has already embedded it for dense
        search (`Retrieval.vector`), so the cost the route adds is the comparison, not the
        encoding. Timing both would measure work the pipeline does either way.
        """
        vector = encoder.encode_query(text)[0]
        start = time.perf_counter()
        decision = router.decide(vector)
        took_ms.append((time.perf_counter() - start) * 1000)
        return decision

    # The six retrieval kinds, on the held-out split.
    per_question: list[dict[str, Any]] = []
    confusion: Counter[tuple[str, str]] = Counter()
    for q in measured:
        d = decide(q.question)
        confusion[(q.category, d.route)] += 1
        per_question.append({"id": q.id, "expected": q.category, "route": d.route,
                             "nearest": d.nearest, "confident": d.confident,
                             "score": round(d.score, 4), "margin": round(d.margin, 4)})  # fmt: skip
    correct = sum(1 for r in per_question if r["route"] == r["expected"])
    accuracy = correct / len(per_question)

    # The counting questions, held out from the examples that built the centroid.
    counting: list[dict[str, Any]] = []
    for q in extra["questions"]:
        d = decide(q["question"])
        counting.append({"id": q["id"], "route": d.route, "confident": d.confident,
                         "score": round(d.score, 4), "margin": round(d.margin, 4)})  # fmt: skip
    found = sum(1 for r in counting if r["route"] == AGGREGATION)
    recall = found / len(counting) if counting else 0.0

    # Counting words, not a count: these must stay on the retrieval path.
    traps: list[dict[str, Any]] = []
    for q in extra["traps"]:
        d = decide(q["question"])
        traps.append({"id": q["id"], "route": d.route, "nearest": d.nearest,
                      "margin": round(d.margin, 4), "why": q["why"]})  # fmt: skip

    false_aggregations = ([r for r in per_question if r["route"] == AGGREGATION]
                          + [r for r in traps if r["route"] == AGGREGATION])  # fmt: skip

    print(f"\nrouting accuracy ({args.split}): {accuracy:.3f}  ({correct}/{len(per_question)})")
    print(
        f"counting questions reaching the aggregation route: {recall:.3f} ({found}/{len(counting)})"
    )
    print(f"false aggregations: {len(false_aggregations)} "
          f"(over {len(per_question)} {args.split} questions and {len(traps)} traps)")  # fmt: skip
    if took_ms:
        print(
            f"decision: {sum(took_ms) / len(took_ms):.3f} ms mean, {max(took_ms):.3f} ms worst"
            " (embedding excluded: the pipeline already has the vector)"
        )
    print("\nper route:")
    for route in sorted({r["expected"] for r in per_question}):
        rows = [r for r in per_question if r["expected"] == route]
        hit = sum(1 for r in rows if r["route"] == route)
        unsure = sum(1 for r in rows if not r["confident"])
        print(f"  {route:18} {hit}/{len(rows)}  unsure {unsure}")

    if args.show_failures:
        print("\nwrong route:")
        for r in per_question:
            if r["route"] != r["expected"]:
                print(f"  {r['id']:12} {r['expected']:18} -> {r['route']:18} "
                      f"nearest {r['nearest']:18} margin {r['margin']}")  # fmt: skip
        print("\ncounting questions not routed:")
        for r in counting:
            if r["route"] != AGGREGATION:
                print(f"  {r['id']:8} -> {r['route']:18} margin {r['margin']}")

    path_out = write_result(
        settings.results_dir,
        {
            "date": date.today().isoformat(),
            "name": f"router_{args.split}",
            "config": {
                "embedding_model": settings.embedding_model,
                "min_margin": router.min_margin,
                "aggregation_margin": router.aggregation_margin,
                "default_route": router.default,
                "examples": {r: len(t) for r, t in sorted(examples.items())},
                "golden_set": str(golden),
                "aggregation_set": str(extra_path),
            },
            "metrics": {
                "accuracy": round(accuracy, 4),
                "correct": correct,
                "questions": len(per_question),
                "aggregation_recall": round(recall, 4),
                "false_aggregations": len(false_aggregations),
                "decision_ms_mean": round(sum(took_ms) / len(took_ms), 4) if took_ms else None,
                "decision_ms_worst": round(max(took_ms), 4) if took_ms else None,
            },
            "confusion": {f"{a} -> {b}": n for (a, b), n in sorted(confusion.items())},
            "per_question": per_question,
            "counting": counting,
            "traps": traps,
        },
    )
    print(f"\nwrote {path_out}")

    failed = False
    if len(false_aggregations) > args.max_false_aggregations:
        logger.error("%d non-counting questions reached the counting path (allowed %d): %s",
                     len(false_aggregations), args.max_false_aggregations,
                     ", ".join(str(r["id"]) for r in false_aggregations))  # fmt: skip
        failed = True
    if args.min_aggregation_recall is not None and recall < args.min_aggregation_recall:
        logger.error("only %.3f of the counting questions reached the counting route "
                     "(floor %.3f)", recall, args.min_aggregation_recall)  # fmt: skip
        failed = True
    if args.floor is not None and accuracy < args.floor:
        logger.error("routing accuracy %.3f is below the floor %.3f", accuracy, args.floor)
        failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
