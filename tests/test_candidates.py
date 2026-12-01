"""Rerank candidates: ids pinned from the question and the general + regulation pool."""

from typing import Any
from unittest.mock import MagicMock

from reglens.retrieval.search import Hit, fetch_pinned, merge_candidates, pinned_ids


def hit(cid: str) -> Hit:
    return Hit(cid, 0.0, {"parent_id": cid, "text": cid})


def test_incident_provider_and_policy_ids_are_found_in_the_question() -> None:
    parents, docs = pinned_ids("Was INC-0010 late under POL-005? See also PRV-003 and INC-0010.")
    assert parents == ["incident_log#INC-0010", "register#PRV-003"]  # deduplicated
    assert docs == ["POL-005"]


def test_no_id_and_partial_ids_pin_nothing() -> None:
    assert pinned_ids("When must a major incident be notified?") == ([], [])
    assert pinned_ids("INC-10, PRV-0031, XPOL-005x") == ([], [])


def test_pinned_chunks_are_the_most_similar_among_the_pinned_ids() -> None:
    client: Any = MagicMock()
    point = MagicMock(id="c1", score=0.8, payload={"parent_id": "register#PRV-003"})
    client.query_points.return_value = MagicMock(points=[point])
    hits = fetch_pinned(client, "coll", [0.1, 0.2], ["register#PRV-003"], ["POL-005"],
                        limit=4, langue="en")  # fmt: skip
    assert [h.chunk_id for h in hits] == ["c1"] and hits[0].score == 0.8
    kwargs = client.query_points.call_args.kwargs
    assert kwargs["limit"] == 4 and kwargs["using"] == "dense"  # 4 closest to the question
    flt = kwargs["query_filter"]
    assert {c.key for c in flt.should} == {"parent_id", "doc_id"}  # either one matches
    assert [c.key for c in flt.must] == ["langue"]


def test_without_ids_qdrant_is_not_called() -> None:
    client: Any = MagicMock()
    assert fetch_pinned(client, "coll", [0.1], [], [], limit=4) == []
    client.query_points.assert_not_called()


def test_pinned_chunks_take_places_from_the_general_hits() -> None:
    pinned = [hit("p1"), hit("g1")]
    general = [hit(f"g{i}") for i in range(1, 20)]
    regulation = [hit("g2"), hit("r1"), hit("r2"), hit("r3")]
    pool = [h.chunk_id for h in merge_candidates(pinned, general, regulation, 4, 2)]
    # 2 pinned + 2 general = 4, then 2 regulation hits not already taken
    assert pool == ["p1", "g1", "g2", "g3", "r1", "r2"]


def test_the_pool_fills_up_to_twenty_from_both_lists() -> None:
    general = [hit(f"g{i}") for i in range(20)]
    regulation = [hit(f"r{i}") for i in range(20)]
    pool = merge_candidates([], general, regulation, 12, 8)
    assert len(pool) == 20 and sum(h.chunk_id.startswith("r") for h in pool) == 8


def test_the_pool_never_exceeds_twenty_with_pinned_chunks() -> None:
    pinned = [hit(f"p{i}") for i in range(4)]
    general = [hit(f"g{i}") for i in range(20)]
    regulation = [hit(f"r{i}") for i in range(20)]
    pool = [h.chunk_id for h in merge_candidates(pinned, general, regulation, 12, 8)]
    assert len(pool) == 20
    assert pool[:4] == ["p0", "p1", "p2", "p3"] and pool[4:12] == [f"g{i}" for i in range(8)]


def test_missing_payload_indexes_are_added_to_an_existing_collection() -> None:
    from reglens.retrieval.index import FILTER_FIELDS, ensure_collection

    client: Any = MagicMock()
    client.collection_exists.return_value = True
    client.get_collection.return_value = MagicMock(
        payload_schema={f: "keyword" for f in FILTER_FIELDS if f not in ("unit", "topic")}
    )
    assert ensure_collection(client, "coll", dim=4) is False
    client.create_collection.assert_not_called()
    added = [c.args[1] for c in client.create_payload_index.call_args_list]
    assert added == ["unit", "topic"]
