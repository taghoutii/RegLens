"""Measure the API's PII masking on the golden set: questions and answers.

Usage (repository root, virtual environment active):
    python scripts/measure/measure_pii_guard.py

Runs the API's guard (reglens/api/pii_guard.py: the ingestion masker plus a filter for
legal references read as names) offline, without Qdrant or any LLM call:
  - on the 112 golden questions (dev + test): spans the masker alone would mask, what is
    masked after the filter, questions whose text changes (their generator request would
    change), and whether the INC/PRV/POL ids written in a question are still found;
  - on the stored answers of the generation results (one per golden question): spans the
    masker alone would mask, and what is masked after the filter.
Also times the masker's start (spaCy models) and each call.

Writes results/<date>_pii_api_guard.json: ids, entity types and counts; a span text only
for spans the filter drops (legal references such as "DORA Art", never a name).
"""

import json
import statistics
import time
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

from reglens.api.pii_guard import PiiGuard
from reglens.config import get_settings
from reglens.corpus.sources import Language
from reglens.evaluation.golden_set import load
from reglens.evaluation.results import write_result
from reglens.generation.pipeline import guard_aliases
from reglens.ingestion.pii import ENTITIES, PiiMasker
from reglens.retrieval.search import pinned_ids

# Measurement inputs: the generation results holding the stored answers.
ANSWER_FILES = ["results/2026-12-15_generation_dev.json", "results/2026-12-15_generation_test.json"]
RULE_NOTE = (
    "Reference filter, on questions and answers (PERSON spans made only of legal structure "
    "words, 'Art', act names, numbers): built on the dev answer dev-log-03; the test "
    "answers test-reg-01 and test-fac-11 only confirm it."
)


def ms_stats(values: list[float]) -> dict[str, float]:
    return {"median": round(statistics.median(values), 1),
            "p95": round(statistics.quantiles(values, n=20, method="inclusive")[-1], 1),
            "max": round(max(values), 1)}  # fmt: skip


def timed(fn: Any, *args: Any) -> tuple[Any, float]:
    t0 = time.perf_counter()
    out = fn(*args)
    return out, (time.perf_counter() - t0) * 1000


def scan(guard: PiiGuard, items: list[tuple[str, str, str]]) -> dict[str, Any]:
    """(id, language, text) items: spans flagged by the masker alone, spans masked after
    the filter, ids of the changed texts, and the time of each masking call."""
    flagged: list[dict[str, Any]] = []
    masked: list[dict[str, str]] = []
    changed, ms_list = [], []
    for item_id, language, text in items:
        lang: Language = language  # type: ignore[assignment]  # "en" or "fr"
        for x in guard.masker.find(text, lang):  # the ingestion masker alone
            dropped = guard.drops(text, x)
            entry = {"id": item_id, "entity": x.entity_type, "dropped_by_filter": dropped}
            if dropped:  # a legal reference, not personal data
                entry["span"] = text[x.start : x.end]
            flagged.append(entry)
        (out, counts), ms = timed(guard.mask, text, language)
        ms_list.append(ms)
        masked += [{"id": item_id, "entity": e} for e, n in counts.items() for _ in range(n)]
        if out != text:
            changed.append(item_id)
    return {"flagged_by_masker": flagged, "masked_after_filter": masked, "changed": changed,
            "ms": ms_list}  # fmt: skip


def main() -> int:
    settings = get_settings()
    t0 = time.perf_counter()
    guard = PiiGuard(PiiMasker(settings), guard_aliases(settings.sources_file))
    load_seconds = time.perf_counter() - t0

    questions = load(settings.data_dir / "golden_set" / "questions.yaml")
    q = scan(guard, [(x.id, x.language, x.question) for x in questions])
    ids_changed = []
    for x in questions:
        if pinned_ids(guard.mask(x.question, x.language)[0]) != pinned_ids(x.question):
            ids_changed.append(x.id)

    answers: list[dict[str, Any]] = []
    for f in ANSWER_FILES:
        answers += json.loads(Path(f).read_text(encoding="utf-8"))["per_question"]
    a = scan(guard, [(r["id"], r["language"], r["answer"]) for r in answers])
    guard.close()

    result = {
        "date": date.today().isoformat(),
        "name": "pii_api_guard",
        "config": {
            "entities": ENTITIES,
            "score_threshold": settings.pii_score_threshold,
            "spacy_models": settings.pii_spacy_models,
            "answer_files": ANSWER_FILES,
            "answer_filter": RULE_NOTE,
        },
        "questions": {
            "n": len(questions),
            "per_split": dict(Counter(x.split for x in questions)),
            "flagged_by_masker": q["flagged_by_masker"],
            "masked_after_filter": q["masked_after_filter"],
            "changed": q["changed"],
            "with_ids": sum(1 for x in questions if any(pinned_ids(x.question))),
            "ids_changed": ids_changed,
        },
        "answers": {
            "n": len(answers),
            "flagged_by_masker": a["flagged_by_masker"],
            "masked_after_filter": a["masked_after_filter"],
            "changed": a["changed"],
        },
        "latency_ms": {"mask_question": ms_stats(q["ms"]), "mask_answer": ms_stats(a["ms"])},
        "masker_load_seconds": round(load_seconds, 1),
    }
    path = write_result(settings.results_dir, result)
    print(f"questions: {len(questions)}, flagged {len(q['flagged_by_masker'])}, changed "
          f"{len(q['changed'])}, ids changed {len(ids_changed)}; answers: {len(answers)}, "
          f"flagged {len(a['flagged_by_masker'])}, changed {len(a['changed'])}; masker load "
          f"{load_seconds:.1f} s -> {path}")  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
