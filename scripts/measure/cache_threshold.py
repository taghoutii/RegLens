"""Semantic matching for the answer cache: calibrate a similarity threshold on dev pairs and
check it on held-out test pairs (no LLM call).

This is the experiment behind the decision to match exact questions only: semantic
matching reached 0 wrong hits on dev at 0.98 but let 2 of 48 held-out near misses through
(one word changed in a long question barely moves its vector), so the API cache
(reglens/api/cache.py) no longer uses a vector or a threshold. The exact part of the key
is the one the API uses.

Usage (repository root, virtual environment active; `docker compose up -d` for the
lookup timing, optional):
    python scripts/measure/cache_threshold.py               # dev: the sweep
    python scripts/measure/cache_threshold.py --split test  # held-out check, threshold in use

Input: data/golden_set/cache_pairs_<split>.yaml (paraphrases that should hit, near misses
that should miss) and the golden questions of the split. Each question goes through the API's steps:
PII masking (a masked question is never cached), the exact part of the key
(reglens/api/cache.py) and the bge-m3 dense vector (the one the search uses).

Two checks per threshold t (dev: 0.80 to 0.99, and 0.995; test: only CHOSEN_THRESHOLD,
the value chosen on dev, so the test pairs never take part in the choice):
  - pairwise: a pair hits when the exact parts are equal and cosine >= t;
  - pool: every question of the split is a stored entry and each asked question is looked up among
    them (nearest entry with the same exact part), as the cache does, with the other
    entries as distractors. A paraphrase hit on another entry is a wrong hit.
Reported: paraphrase hit rate; wrong-hit rate on near misses, overall and per type
(exact, language, semantic); refusal entries (out-of-corpus questions) apart; the
and the similarity margins. (The result files of 2026-12-25 also hold the time of a
vector lookup on Redis, measured by an earlier version of this script with the semantic
cache it tested.)

Writes results/<date>_cache_threshold_<split>.json. The threshold is chosen by hand from
the dev file.
"""

import argparse
from datetime import date
from typing import Any

import yaml

from reglens.api.cache import ExactKey
from reglens.api.pii_guard import PiiGuard
from reglens.config import get_settings
from reglens.evaluation.golden_set import load
from reglens.evaluation.results import add_split_argument, write_result
from reglens.generation.pipeline import guard_aliases
from reglens.ingestion.embedding import ChunkEncoder
from reglens.ingestion.pii import PiiMasker

# Measurement constants: the thresholds swept on dev, the pairs files, the threshold
# checked on test.
THRESHOLDS = [round(0.80 + 0.01 * i, 2) for i in range(20)] + [0.995]
PAIRS_FILE = "data/golden_set/cache_pairs_{split}.yaml"
CHOSEN_THRESHOLD = 0.98  # chosen on dev: the lowest value with 0 wrong hits (0.97) + 0.01
KEY_VERSION = "calibration"  # the same for every question: only the question part matters


def rate(n: int, d: int) -> float | None:
    return round(n / d, 3) if d else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    add_split_argument(parser)
    split = parser.parse_args().split
    pairs_file = PAIRS_FILE.format(split=split)
    thresholds = THRESHOLDS if split == "dev" else [CHOSEN_THRESHOLD]
    settings = get_settings()
    aliases = guard_aliases(settings.sources_file)
    key = ExactKey(aliases, KEY_VERSION)
    guard = PiiGuard(PiiMasker(settings), aliases)
    encoder = ChunkEncoder(settings.embedding_model, max_length=settings.embedding_max_length,
                           token_budget=settings.embedding_token_budget,
                           threads=settings.torch_threads)  # fmt: skip

    def prepare(text: str, language: str) -> dict[str, Any]:
        masked, counts = guard.mask(text, language)
        return {"masked": bool(counts), "exact": key.exact_part(masked, language),
                "parts": key.parts(masked, language),
                "vector": encoder.encode_query(masked)[0]}  # fmt: skip

    golden = [q for q in load(settings.data_dir / "golden_set" / "questions.yaml")
              if q.split == split]  # fmt: skip
    entries = [{"id": q.id, "refusal": q.category == "out_of_corpus",
                **prepare(q.question, q.language)} for q in golden]  # fmt: skip
    entry = {e["id"]: e for e in entries}
    pairs = yaml.safe_load(open(pairs_file, encoding="utf-8"))["pairs"]

    def cosine(a: list[float], b: list[float]) -> float:
        return sum(x * y for x, y in zip(a, b, strict=True))  # unit vectors

    rows = []
    for p in pairs:
        stored = entry[p["stored"]]
        asked = prepare(p["asked"], p["language"])
        same_key = not asked["masked"] and not stored["masked"] and \
            asked["exact"] == stored["exact"]  # fmt: skip
        candidates = [e for e in entries if e["exact"] == asked["exact"] and not e["masked"]]
        nearest = max(candidates, key=lambda e: cosine(asked["vector"], e["vector"]),
                      default=None)  # fmt: skip
        rows.append({
            "id": p["id"], "kind": p["kind"], "type": p.get("type"), "stored": p["stored"],
            "refusal_entry": stored["refusal"], "masked": asked["masked"],
            "same_exact": same_key,
            "similarity": round(cosine(asked["vector"], stored["vector"]), 4),
            "pool_nearest": nearest["id"] if nearest else None,
            "pool_similarity": round(cosine(asked["vector"], nearest["vector"]), 4)
            if nearest else None,
            "exact_asked": asked["parts"], "exact_stored": stored["parts"],
        })  # fmt: skip
    guard.close()

    para = [r for r in rows if r["kind"] == "paraphrase"]
    miss = [r for r in rows if r["kind"] == "near_miss"]
    para_groups = {"all": para, "answers": [r for r in para if not r["refusal_entry"]],
                   "refusals": [r for r in para if r["refusal_entry"]]}  # fmt: skip
    miss_groups = {"all": miss, "refusal_entries": [r for r in miss if r["refusal_entry"]]}
    miss_groups |= {k: [r for r in miss if r["type"] == k] for k in ("exact", "language",
                                                                    "semantic")}  # fmt: skip

    def sweep(t: float) -> dict[str, Any]:
        def pair_hit(r: dict[str, Any]) -> bool:
            return bool(r["same_exact"] and r["similarity"] >= t)

        def pool_hit(r: dict[str, Any]) -> bool:
            return r["pool_nearest"] is not None and r["pool_similarity"] >= t

        out: dict[str, Any] = {"threshold": t}
        for name, group in para_groups.items():
            out[f"paraphrase_hit_rate_{name}"] = rate(sum(map(pair_hit, group)), len(group))
            right = sum(pool_hit(r) and r["pool_nearest"] == r["stored"] for r in group)
            out[f"pool_paraphrase_correct_hit_rate_{name}"] = rate(right, len(group))
        out["pool_paraphrase_wrong_hits"] = [
            f"{r['id']}->{r['pool_nearest']}" for r in para
            if pool_hit(r) and r["pool_nearest"] != r["stored"]
        ]  # fmt: skip
        for name, group in miss_groups.items():
            out[f"wrong_hit_rate_{name}"] = rate(sum(map(pair_hit, group)), len(group))
        out["wrong_hits"] = [r["id"] for r in miss if pair_hit(r)]
        out["pool_wrong_hits"] = [f"{r['id']}->{r['pool_nearest']}" for r in miss if pool_hit(r)]
        return out

    para_same = [r["similarity"] for r in rows if r["kind"] == "paraphrase" and r["same_exact"]]
    miss_same = [r["similarity"] for r in rows if r["kind"] == "near_miss" and r["same_exact"]]
    sweeps = [sweep(t) for t in thresholds]
    result: dict[str, Any] = {
        "date": date.today().isoformat(),
        "name": f"cache_threshold_{split}",
        "split": split,
        "pairs_file": pairs_file,
        "threshold_checked": None if split == "dev" else CHOSEN_THRESHOLD,
        "embedding_model": settings.embedding_model,
        "counts": {
            "questions": len(entries),
            "paraphrases": sum(r["kind"] == "paraphrase" for r in rows),
            "paraphrases_refusal_entries": sum(
                r["kind"] == "paraphrase" and r["refusal_entry"] for r in rows
            ),  # fmt: skip
            "near_misses": {
                k: sum(r.get("type") == k for r in rows) for k in ("exact", "language", "semantic")
            },  # fmt: skip
            "masked_questions": sum(r["masked"] for r in rows) + sum(e["masked"] for e in entries),
        },
        "paraphrases_with_another_exact_part": [
            {"id": r["id"], "asked": r["exact_asked"], "stored": r["exact_stored"]}
            for r in rows
            if r["kind"] == "paraphrase" and not r["same_exact"]
        ],  # fmt: skip
        "near_misses_not_caught_by_the_exact_part": [
            r["id"] for r in rows if r["kind"] == "near_miss" and r["same_exact"]
        ],
        "margins": {
            "lowest_paraphrase_similarity_same_exact": min(para_same) if para_same else None,
            "highest_near_miss_similarity_same_exact": max(miss_same) if miss_same else None,
        },
        "sweep": sweeps,
        "per_pair": [{k: v for k, v in r.items() if not k.startswith("exact_")} for r in rows],
    }
    path = write_result(settings.results_dir, result)
    print(f"{path}")
    print("t      para  para_ans para_ref | wrong  exact lang  sem   ref | pool wrong")
    for s in sweeps:
        print(f"{s['threshold']:<6} {s['paraphrase_hit_rate_all']:<5} "
              f"{s['paraphrase_hit_rate_answers']:<8} {s['paraphrase_hit_rate_refusals']:<8} | "
              f"{s['wrong_hit_rate_all']:<6} {s['wrong_hit_rate_exact']:<5} "
              f"{s['wrong_hit_rate_language']:<5} {s['wrong_hit_rate_semantic']:<5} "
              f"{s['wrong_hit_rate_refusal_entries']:<5} | "
              f"{len(s['pool_wrong_hits']) + len(s['pool_paraphrase_wrong_hits'])}")  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
