"""The Qdrant index: one collection per chunking strategy.

Each point is one chunk: a named dense vector (`dense`, 1024 dimensions, cosine, HNSW),
a named sparse vector (`sparse`, bge-m3 lexical weights) and the chunk metadata as
payload (text, context, doc_id, parent_id, type_doc, reglement, article, langue...).
Point ids are the deterministic chunk ids, so loading again overwrites instead of
duplicating; points of chunks that no longer exist are deleted.
"""

import logging
import time
from collections.abc import Sequence

from qdrant_client import QdrantClient, models

from reglens.ingestion.chunking import Chunk
from reglens.ingestion.embedding import ChunkVectors

logger = logging.getLogger(__name__)

DENSE = "dense"
SPARSE = "sparse"
# Payload fields used as search filters get an index (exact-match keyword index); unit,
# topic and classification serve the incident link lookups.
FILTER_FIELDS = ("type_doc", "reglement", "langue", "doc_id", "parent_id", "unit", "topic",
                 "classification")  # fmt: skip


def collection_name(prefix: str, strategy: str) -> str:
    return f"{prefix}_{strategy}"


def ensure_collection(client: QdrantClient, name: str, dim: int) -> bool:
    """Create the collection if missing, and any missing payload index (also on an existing
    collection). True if the collection was created."""
    created = not client.collection_exists(name)
    if created:
        client.create_collection(
            name,
            vectors_config={DENSE: models.VectorParams(size=dim, distance=models.Distance.COSINE)},
            sparse_vectors_config={SPARSE: models.SparseVectorParams()},
        )
    indexed = client.get_collection(name).payload_schema or {}
    for f in FILTER_FIELDS:
        if f not in indexed:
            client.create_payload_index(name, f, field_schema=models.PayloadSchemaType.KEYWORD)
    return created


def build_points(chunks: Sequence[Chunk], vectors: ChunkVectors) -> list[models.PointStruct]:
    """One point per chunk; vectors must be in the same order as the chunks."""
    if [c.chunk_id for c in chunks] != vectors.chunk_ids:
        raise ValueError("vectors and chunks are not in the same order")
    points = []
    for c, dense, sparse in zip(chunks, vectors.dense, vectors.sparse, strict=True):
        ids = sorted(sparse)
        points.append(models.PointStruct(
            id=c.chunk_id,
            vector={
                DENSE: dense.tolist(),
                SPARSE: models.SparseVector(indices=ids, values=[sparse[i] for i in ids]),
            },
            payload=c.model_dump(),
        ))  # fmt: skip
    return points


def upsert(client: QdrantClient, name: str, points: Sequence[models.PointStruct],
           batch_size: int) -> list[float]:  # fmt: skip
    """Insert in batches; returns the seconds of each batch (vectors precomputed)."""
    seconds = []
    for i in range(0, len(points), batch_size):
        t0 = time.perf_counter()
        client.upsert(name, points=list(points[i : i + batch_size]), wait=True)
        seconds.append(time.perf_counter() - t0)
    return seconds


def delete_stale(client: QdrantClient, name: str, keep: set[str]) -> int:
    """Delete the points whose id is not in `keep` (chunks removed by a rebuild)."""
    stale: list[str] = []
    offset: models.ExtendedPointId | None = None
    while True:
        records, offset = client.scroll(name, limit=1000, offset=offset,
                                        with_payload=False, with_vectors=False)  # fmt: skip
        stale += [str(r.id) for r in records if str(r.id) not in keep]
        if offset is None:
            break
    if stale:
        client.delete(name, points_selector=models.PointIdsList(points=list(stale)))
    return len(stale)
