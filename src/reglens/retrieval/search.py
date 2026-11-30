"""Search in the Qdrant index: dense, sparse, and hybrid (the two fused with RRF).

Reciprocal Rank Fusion gives each chunk 1 / (k + rank) in every list where it appears and
adds them up. Only ranks are used, so the dense (cosine) and sparse (dot product)
scores, which are on different scales, never need to be compared.
"""

import re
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


# ---------- rerank candidates ----------

ID_PATTERNS = {
    "incident": re.compile(r"\bINC-\d{4}\b"),
    "provider": re.compile(r"\bPRV-\d{3}\b"),
    "policy": re.compile(r"\bPOL-\d{3}\b"),
}


def pinned_ids(question: str) -> tuple[list[str], list[str]]:
    """Record ids written in the question: (parent_ids of incidents and providers,
    doc_ids of policies). Their chunks join the rerank candidates; an id search would
    otherwise depend on the embedding of a code like "INC-0010"."""
    parents = [f"incident_log#{i}" for i in ID_PATTERNS["incident"].findall(question)]
    parents += [f"register#{i}" for i in ID_PATTERNS["provider"].findall(question)]
    docs = ID_PATTERNS["policy"].findall(question)
    return list(dict.fromkeys(parents)), list(dict.fromkeys(docs))


def fetch_pinned(client: QdrantClient, collection: str, vector: list[float],
                 parent_ids: Sequence[str], doc_ids: Sequence[str], limit: int,
                 langue: str | None = None) -> list[Hit]:  # fmt: skip
    """The `limit` chunks of the pinned records and policies most similar to the question
    (a dense search restricted to them)."""
    if not parent_ids and not doc_ids:
        return []
    should: list[models.Condition] = []
    if parent_ids:
        should.append(
            models.FieldCondition(key="parent_id", match=models.MatchAny(any=list(parent_ids)))
        )
    if doc_ids:
        should.append(models.FieldCondition(key="doc_id", match=models.MatchAny(any=list(doc_ids))))
    must: list[models.Condition] = []
    if langue:
        must.append(models.FieldCondition(key="langue", match=models.MatchValue(value=langue)))
    res = client.query_points(collection, query=vector, using=DENSE, limit=limit,
                              query_filter=models.Filter(should=should, must=must),
                              with_payload=True)  # fmt: skip
    return [Hit(str(p.id), p.score, p.payload or {}) for p in res.points]


def merge_candidates(pinned: Sequence[Hit], general: Sequence[Hit], regulation: Sequence[Hit],
                     n_general: int, n_regulation: int) -> list[Hit]:  # fmt: skip
    """Rerank candidates, at most `n_general + n_regulation`: the pinned chunks take places
    from the general hits (pinned + general = `n_general`), then the first `n_regulation`
    regulation hits not already taken (deduplicated by chunk)."""
    out: list[Hit] = []
    seen: set[str] = set()

    def take(hits: Sequence[Hit], limit: int | None) -> None:
        added = 0
        for h in hits:
            if limit is not None and added >= limit:
                return
            if h.chunk_id not in seen:
                seen.add(h.chunk_id)
                out.append(h)
                added += 1

    take(pinned, n_general)
    take(general, n_general - len(out))
    take(regulation, n_regulation)
    return out
