"""Chunk vectors and the Qdrant points built from them, without the model or Qdrant."""

from pathlib import Path
from typing import Any

import pytest
import torch

from reglens.ingestion.chunking import Chunk
from reglens.ingestion.embedding import (
    ChunkEncoder,
    ChunkVectors,
    ChunkVectorStore,
    stratified_sample,
    token_budget_batches,
)
from reglens.retrieval.index import DENSE, SPARSE, build_points


def make_chunk(i: int, *, type_doc: Any = "regulations", langue: Any = "en",
               context: str | None = "DORA — Article 19") -> Chunk:  # fmt: skip
    return Chunk(chunk_id=f"00000000-0000-0000-0000-{i:012d}", strategy="structure_semantic",
                 kind="text", position=0, text=f"Text {i}.", n_tokens=3, doc_id="dora",
                 parent_id=f"dora#art-{i}", source="data/raw/regulations/dora_en.html",
                 type_doc=type_doc, reglement="DORA", article=str(i), langue=langue,
                 references=[], context=context)  # fmt: skip


def fill(store: ChunkVectorStore, chunks: list[Chunk]) -> None:
    for c in chunks:
        store.put(c.embedding_text(), torch.ones(4) * len(c.text), {7: 0.5, 2: 0.1})


def test_vectors_are_reused_after_a_restart(tmp_path: Path) -> None:
    chunks = [make_chunk(1), make_chunk(2)]
    store = ChunkVectorStore(tmp_path, "structure_semantic", "model-a")
    fill(store, chunks)
    store.save(chunks, {"threshold": 0.4561})
    again = ChunkVectorStore(tmp_path, "structure_semantic", "model-a")
    assert again.loaded == 2 and again.meta["threshold"] == 0.4561
    vecs = again.vectors(chunks)
    assert vecs.chunk_ids == [c.chunk_id for c in chunks]
    assert vecs.sparse[0] == {7: 0.5, 2: 0.1}


def test_the_key_is_the_embedded_text_with_its_context(tmp_path: Path) -> None:
    store = ChunkVectorStore(tmp_path, "structure_semantic", "model-a")
    fill(store, [make_chunk(1)])
    assert store.get(make_chunk(1).embedding_text()) is not None
    assert store.get(make_chunk(1, context=None).embedding_text()) is None


def test_another_model_reuses_nothing(tmp_path: Path) -> None:
    chunks = [make_chunk(1)]
    store = ChunkVectorStore(tmp_path, "structure_semantic", "model-a")
    fill(store, chunks)
    store.save(chunks, {})
    assert ChunkVectorStore(tmp_path, "structure_semantic", "model-b").loaded == 0


def test_saving_keeps_only_the_current_chunks(tmp_path: Path) -> None:
    store = ChunkVectorStore(tmp_path, "structure_semantic", "model-a")
    fill(store, [make_chunk(1), make_chunk(2)])
    store.save([make_chunk(2)], {})
    assert ChunkVectorStore(tmp_path, "structure_semantic", "model-a").loaded == 1


def test_batches_respect_the_token_budget_and_cover_every_text() -> None:
    lengths = [500, 10, 12, 300, 11, 499]
    batches = token_budget_batches(lengths, budget=1000)
    assert sorted(i for b in batches for i in b) == list(range(len(lengths)))
    for b in batches:
        assert len(b) * max(lengths[i] for i in b) <= 1000 or len(b) == 1
    assert batches[0] == [1, 4, 2]  # shortest texts first, together


def test_a_text_over_the_budget_gets_its_own_batch() -> None:
    assert token_budget_batches([5000, 10], budget=1000) == [[1], [0]]


def test_the_sample_covers_every_type_and_language() -> None:
    chunks = [make_chunk(i) for i in range(90)]
    chunks += [make_chunk(100 + i, langue="fr") for i in range(9)]
    chunks += [make_chunk(200, type_doc="register", context=None)]
    sample = stratified_sample(chunks, 10, seed=42)
    groups = {(c.type_doc, c.langue) for c in sample}
    assert groups == {("regulations", "en"), ("regulations", "fr"), ("register", "en")}
    assert 9 <= len(sample) <= 12
    assert sample == stratified_sample(chunks, 10, seed=42)  # reproducible


def test_points_carry_both_named_vectors_and_the_metadata() -> None:
    chunks = [make_chunk(1)]
    vecs = ChunkVectors(chunk_ids=[chunks[0].chunk_id], dense=torch.ones(1, 4),
                        sparse=[{9: 0.3, 2: 0.7}])  # fmt: skip
    (point,) = build_points(chunks, vecs)
    assert point.id == chunks[0].chunk_id
    assert isinstance(point.vector, dict)
    assert point.vector[DENSE] == [1.0, 1.0, 1.0, 1.0]
    sparse: Any = point.vector[SPARSE]
    assert sparse.indices == [2, 9] and sparse.values == [0.7, 0.3]
    assert point.payload is not None
    assert point.payload["parent_id"] == "dora#art-1" and point.payload["context"]


def test_points_refuse_vectors_in_another_order() -> None:
    chunks = [make_chunk(1), make_chunk(2)]
    vecs = ChunkVectors(chunk_ids=[chunks[1].chunk_id, chunks[0].chunk_id],
                        dense=torch.ones(2, 4), sparse=[{}, {}])  # fmt: skip
    with pytest.raises(ValueError):
        build_points(chunks, vecs)


def test_nothing_is_embedded_when_every_vector_is_on_disk(tmp_path: Path) -> None:
    class NoModel:
        def __getattr__(self, name: str) -> Any:
            raise AssertionError("the model must not be called")

    chunks = [make_chunk(1), make_chunk(2)]
    store = ChunkVectorStore(tmp_path, "structure_semantic", "model-a")
    fill(store, chunks)
    encoder = ChunkEncoder.__new__(ChunkEncoder)  # no model loaded
    encoder.model, encoder.max_length, encoder.token_budget = NoModel(), 1024, 8192
    stats = encoder.fill(store, chunks)
    assert (stats.computed, stats.reused, stats.seconds) == (0, 2, 0.0)
