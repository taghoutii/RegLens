"""One retrieval call: embed the question, search, fuse, optionally rerank; time each stage.

With reranking (hybrid mode), the candidates are a pool: the chunks of any incident,
provider or policy id written in the question, ~12 general hybrid hits and ~8 hybrid hits
among regulations only (deduplicated), so a rule can be reranked next to the policy
sections that paraphrase it."""

import time
from dataclasses import dataclass, field

from qdrant_client import QdrantClient

from reglens.config import Settings
from reglens.ingestion.chunking import MAIN_STRATEGY
from reglens.ingestion.embedding import ChunkEncoder, SparseVector
from reglens.observability import tracing
from reglens.retrieval.index import collection_name
from reglens.retrieval.rerank import Reranker
from reglens.retrieval.search import (
    Hit,
    Mode,
    dense_search,
    fetch_pinned,
    make_filter,
    merge_candidates,
    pinned_ids,
    rrf_fuse,
    sparse_search,
)


@dataclass
class Retrieval:
    hits: list[Hit]  # final order (reranked when asked)
    before_rerank: list[Hit] | None = None  # the rerank candidates, in pool order
    hybrid: list[Hit] | None = None  # plain hybrid list (no pool), for comparisons
    pinned: int = 0  # chunks added because their id is written in the question
    ms: dict[str, float] = field(default_factory=dict)  # milliseconds per stage
    vector: list[float] = field(default_factory=list)  # the question's dense vector


class Retriever:
    def __init__(self, settings: Settings, *, rerank: bool, strategy: str = MAIN_STRATEGY,
                 encoder: ChunkEncoder | None = None) -> None:  # fmt: skip
        self.settings = settings
        self.client = QdrantClient(url=settings.qdrant_url, timeout=settings.qdrant_timeout_seconds)
        self.collection = collection_name(settings.qdrant_collection_prefix, strategy)
        self.encoder = encoder or ChunkEncoder(
            settings.embedding_model,
            max_length=settings.embedding_max_length,
            token_budget=settings.embedding_token_budget,
            threads=settings.torch_threads,
        )
        self.reranker = None
        if rerank:
            self.reranker = Reranker(
                settings.reranker_model,
                max_length=settings.reranker_max_length,
                batch_size=settings.reranker_batch_size,
                int8=settings.reranker_int8,
                threads=settings.torch_threads,
            )
        self.encoder.encode_query("warm-up")  # the first call is slow; keep it out of timings

    def search(self, question: str, *, mode: Mode, k: int, rerank: bool = False,
               langue: str | None = None, doc_type: str | None = None,
               vectors: tuple[list[float], SparseVector] | None = None) -> Retrieval:  # fmt: skip
        ms: dict[str, float] = {}

        def lap(stage: str, t0: float) -> None:
            ms[stage] = round((time.perf_counter() - t0) * 1000, 1)

        if vectors is not None:
            # The caller embedded this question already - the API routes on the dense vector
            # before it searches - so embedding it again would double the cost of every
            # question to save nothing. No "embed" stage is reported: it did not run here.
            dense_vec, sparse_vec = vectors
        else:
            with tracing.span("encode_query"):
                t = time.perf_counter()
                dense_vec, sparse_vec = self.encoder.encode_query(question)
                lap("embed", t)
        flt = make_filter(langue, doc_type)
        n = max(k, self.settings.search_candidates)
        lists: list[list[Hit]] = []
        with tracing.span("general_search", metadata={"mode": mode}) as obs:
            if mode in ("dense", "hybrid"):
                t = time.perf_counter()
                lists.append(dense_search(self.client, self.collection, dense_vec, n, flt))
                lap("dense", t)
            if mode in ("sparse", "hybrid"):
                t = time.perf_counter()
                lists.append(sparse_search(self.client, self.collection, sparse_vec, n, flt))
                lap("sparse", t)
            if mode == "hybrid":
                t = time.perf_counter()
                hits = rrf_fuse(lists, self.settings.rrf_k, n)
                lap("fuse", t)
            else:
                hits = lists[0]
            obs.update(output={"hits": len(hits)})
        if not rerank:
            return Retrieval(hits[:k], ms=ms, vector=dense_vec)
        if self.reranker is None:
            raise ValueError("Retriever built without a reranker")
        candidates, pinned = hits, 0
        if mode == "hybrid":
            t = time.perf_counter()
            candidates, pinned = self.pool(question, dense_vec, sparse_vec, hits, langue,
                                           doc_type)  # fmt: skip
            lap("pool", t)
        with tracing.span("rerank", input={"candidates": len(candidates)}) as obs:
            t = time.perf_counter()
            reranked = self.reranker.rerank(question, candidates)
            lap("rerank", t)
            obs.update(output=[{"id": h.parent_id, "score": round(h.score, 4)}
                               for h in reranked[:k]])  # fmt: skip
        return Retrieval(reranked[:k], before_rerank=candidates, hybrid=hits, pinned=pinned,
                         ms=ms, vector=dense_vec)  # fmt: skip

    def pool(
        self,
        question: str,
        dense_vec: list[float],
        sparse_vec: SparseVector,
        general: list[Hit],
        langue: str | None,
        doc_type: str | None,
    ) -> tuple[list[Hit], int]:
        """(candidates, number pinned): pinned ids (at most rerank_max_pinned, the most
        similar to the question) + general hybrid hits up to rerank_general in all +
        rerank_regulation regulation-only hybrid hits; 20 at most."""
        s = self.settings
        regulation: list[Hit] = []
        if doc_type is None:  # with a type filter, the general list is already one type
            with tracing.span("regulation_search") as obs:
                flt = make_filter(langue, "regulation")
                n = s.search_candidates
                regulation = rrf_fuse([
                    dense_search(self.client, self.collection, dense_vec, n, flt),
                    sparse_search(self.client, self.collection, sparse_vec, n, flt),
                ], s.rrf_k, n)  # fmt: skip
                obs.update(output={"hits": len(regulation)})
        with tracing.span("pin") as obs:
            parents, docs = pinned_ids(question)
            pinned = fetch_pinned(self.client, self.collection, dense_vec, parents, docs,
                                  s.rerank_max_pinned, langue)  # fmt: skip
            obs.update(input={"ids": parents + docs},
                       output=[h.parent_id for h in pinned])  # fmt: skip
        n_general = s.rerank_general if regulation else s.search_candidates
        pool = merge_candidates(pinned, general, regulation, n_general, s.rerank_regulation)
        return pool, len(pinned)
