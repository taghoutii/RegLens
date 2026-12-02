"""Retrieval metrics on the golden set.

A retrieved chunk is relevant when its (doc_id, parent_id) is one of the question's
evidence items, in either language (EN and FR versions of a regulation share both).
  - Recall@k: share of the question's evidence items found in the top k;
  - MRR@10: 1 / rank of the first relevant chunk in the top 10 (0 if none);
both averaged over questions. Out-of-corpus questions have no evidence and are left out.
"""

from collections.abc import Sequence
from statistics import mean

from reglens.ingestion.chunking import MAIN_STRATEGY

Evidence = tuple[str, str]  # (doc_id, parent_id)


def result_name(split: str, strategy: str) -> str:
    """Result file name: the main strategy keeps `retrieval_<split>`; another strategy
    (a baseline) gets its own suffix, so it never replaces the main result."""
    return f"retrieval_{split}" if strategy == MAIN_STRATEGY else f"retrieval_{split}_{strategy}"


def recall_at(ranked: Sequence[Evidence], evidence: set[Evidence], k: int) -> float:
    if not evidence:
        raise ValueError("recall needs at least one evidence item")
    return len(evidence & set(ranked[:k])) / len(evidence)


def reciprocal_rank(ranked: Sequence[Evidence], evidence: set[Evidence], k: int = 10) -> float:
    for rank, item in enumerate(ranked[:k], 1):
        if item in evidence:
            return 1.0 / rank
    return 0.0


def summarize(rows: Sequence[dict[str, float]]) -> dict[str, float]:
    """Mean of every metric over the rows (one row per question)."""
    return {name: round(mean(r[name] for r in rows), 4) for name in rows[0]} if rows else {}
