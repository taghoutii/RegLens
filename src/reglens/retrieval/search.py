"""Search in the Qdrant index: dense, sparse, and hybrid (the two fused with RRF).

Reciprocal Rank Fusion gives each chunk 1 / (k + rank) in every list where it appears and
adds them up. Only ranks are used, so the dense (cosine) and sparse (dot product)
scores, which are on different scales, never need to be compared.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from qdrant_client import QdrantClient, models

from reglens.ingestion.embedding import SparseVector
from reglens.retrieval.index import DENSE, SPARSE

Mode = Literal["dense", "sparse", "hybrid"]
# Command-line names of the document types -> `type_doc` values in the payload.
DOC_TYPES = {"regulation": "regulations", "policy": "policies", "incident": "logs",
             "provider": "register"}  # fmt: skip


@dataclass
class Hit:
    chunk_id: str
    score: float
    payload: dict[str, Any]

    @property
    def parent_id(self) -> str:
        return str(self.payload["parent_id"])

    @property
    def text(self) -> str:
        """What the reranker reads: the context line and the text, as embedded."""
        context = self.payload.get("context")
        return f"{context}\n{self.payload['text']}" if context else str(self.payload["text"])


def make_filter(langue: str | None = None, doc_type: str | None = None) -> models.Filter | None:
    conditions: list[models.Condition] = []
    if langue:
        conditions.append(models.FieldCondition(key="langue",
                                                match=models.MatchValue(value=langue)))  # fmt: skip
    if doc_type:
        conditions.append(models.FieldCondition(
            key="type_doc", match=models.MatchValue(value=DOC_TYPES[doc_type])))  # fmt: skip
    return models.Filter(must=conditions) if conditions else None


def dense_search(client: QdrantClient, collection: str, vector: list[float], limit: int,
                 flt: models.Filter | None = None) -> list[Hit]:  # fmt: skip
    res = client.query_points(collection, query=vector, using=DENSE, limit=limit,
                              query_filter=flt, with_payload=True)  # fmt: skip
    return [Hit(str(p.id), p.score, p.payload or {}) for p in res.points]


def sparse_search(client: QdrantClient, collection: str, vector: SparseVector, limit: int,
                  flt: models.Filter | None = None) -> list[Hit]:  # fmt: skip
    ids = sorted(vector)
    query = models.SparseVector(indices=ids, values=[vector[i] for i in ids])
    res = client.query_points(collection, query=query, using=SPARSE, limit=limit,
                              query_filter=flt, with_payload=True)  # fmt: skip
    return [Hit(str(p.id), p.score, p.payload or {}) for p in res.points]


def rrf_fuse(rankings: Sequence[Sequence[Hit]], k: int, limit: int) -> list[Hit]:
    """Reciprocal Rank Fusion: score = sum over lists of 1 / (k + rank), rank from 1."""
    scores: dict[str, float] = {}
    hits: dict[str, Hit] = {}
    for ranking in rankings:
        for rank, hit in enumerate(ranking, 1):
            scores[hit.chunk_id] = scores.get(hit.chunk_id, 0.0) + 1.0 / (k + rank)
            hits.setdefault(hit.chunk_id, hit)
    order = sorted(scores, key=lambda cid: -scores[cid])[:limit]
    return [Hit(cid, scores[cid], hits[cid].payload) for cid in order]
