"""Retrieval metrics and RRF on toy rankings."""

import pytest

from reglens.config import Settings
from reglens.evaluation.retrieval_metrics import (
    recall_at,
    reciprocal_rank,
    result_name,
    summarize,
)
from reglens.ingestion.chunking import MAIN_STRATEGY
from reglens.retrieval.index import collection_name
from reglens.retrieval.search import Hit, rrf_fuse

A, B, C, D = ("dora", "dora#art-19"), ("dora", "dora#art-28"), ("psd2", "psd2#art-10"), \
    ("emd2", "emd2#art-7")  # fmt: skip


def test_the_main_strategy_keeps_its_result_name_and_collection() -> None:
    # the default of eval_retrieval.py --strategy: same file name and collection as before
    assert result_name("dev", MAIN_STRATEGY) == "retrieval_dev"
    prefix = Settings().qdrant_collection_prefix
    assert collection_name(prefix, MAIN_STRATEGY) == "reglens_structure_semantic"
    # a baseline never replaces the main result, and has its own collection
    assert result_name("dev", "recursive") == "retrieval_dev_recursive"
    assert collection_name(prefix, "recursive") == "reglens_recursive"


def test_recall_counts_evidence_items_not_chunks() -> None:
    ranked = [C, A, A, D, B]  # A appears twice: still one evidence item
    assert recall_at(ranked, {A, B}, k=3) == 0.5
    assert recall_at(ranked, {A, B}, k=5) == 1.0


def test_recall_without_evidence_is_an_error() -> None:
    with pytest.raises(ValueError):
        recall_at([A], set(), k=5)


def test_reciprocal_rank_uses_the_first_relevant_chunk_within_k() -> None:
    assert reciprocal_rank([C, D, B, A], {A, B}) == pytest.approx(1 / 3)
    assert reciprocal_rank([A], {A}) == 1.0
    assert reciprocal_rank([C] * 10 + [A], {A}, k=10) == 0.0


def test_summarize_averages_each_metric() -> None:
    assert summarize([{"r": 1.0, "m": 0.5}, {"r": 0.0, "m": 0.5}]) == {"r": 0.5, "m": 0.5}


def hit(cid: str) -> Hit:
    return Hit(cid, 0.0, {"parent_id": cid, "text": cid})


def test_rrf_rewards_chunks_found_by_both_lists() -> None:
    dense = [hit("a"), hit("b"), hit("c")]
    sparse = [hit("c"), hit("d"), hit("a")]
    fused = rrf_fuse([dense, sparse], k=60, limit=4)
    assert [h.chunk_id for h in fused][:2] == ["a", "c"]  # in both lists
    assert fused[0].score == pytest.approx(1 / 61 + 1 / 63)
    assert {h.chunk_id for h in fused} == {"a", "b", "c", "d"}


def test_rrf_respects_the_limit() -> None:
    assert len(rrf_fuse([[hit(str(i)) for i in range(30)]], k=60, limit=20)) == 20


def test_rrf_ties_go_to_the_better_dense_rank_whatever_the_order_of_equal_scores() -> None:
    # p and q both score 1/61 + 1/62; p is first in the dense list
    assert [h.chunk_id for h in rrf_fuse([[hit("p"), hit("q")], [hit("q"), hit("p")]],
                                         k=60, limit=2)] == ["p", "q"]  # fmt: skip
    # one list each, same rank: the dense one wins, even with the larger chunk id
    assert [h.chunk_id for h in rrf_fuse([[hit("b")], [hit("a")]], k=60, limit=2)] == ["b", "a"]
