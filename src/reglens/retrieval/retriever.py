"""One retrieval call: embed the question, search, fuse, optionally rerank; time each stage."""

import time
from dataclasses import dataclass, field

from qdrant_client import QdrantClient

from reglens.config import Settings
from reglens.ingestion.chunking import MAIN_STRATEGY
from reglens.ingestion.embedding import ChunkEncoder
from reglens.retrieval.index import collection_name
from reglens.retrieval.rerank import Reranker
from reglens.retrieval.search import (
    Hit,
    Mode,
    dense_search,
    make_filter,
    rrf_fuse,
    sparse_search,
)


@dataclass
class Retrieval:
    hits: list[Hit]  # final order (reranked when asked)
    before_rerank: list[Hit] | None = None
    ms: dict[str, float] = field(default_factory=dict)  # milliseconds per stage


class Retriever:
    def __init__(self, settings: Settings, *, rerank: bool, strategy: str = MAIN_STRATEGY,
                 encoder: ChunkEncoder | None = None) -> None:  # fmt: skip
        self.settings = settings
        self.client = QdrantClient(url=settings.qdrant_url, timeout=30)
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
               langue: str | None = None, doc_type: str | None = None) -> Retrieval:  # fmt: skip
        ms: dict[str, float] = {}

        def lap(stage: str, t0: float) -> None:
            ms[stage] = round((time.perf_counter() - t0) * 1000, 1)

        t = time.perf_counter()
        dense_vec, sparse_vec = self.encoder.encode_query(question)
        lap("embed", t)
        flt = make_filter(langue, doc_type)
        n = max(k, self.settings.search_candidates)
        lists: list[list[Hit]] = []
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
        if not rerank:
            return Retrieval(hits[:k], ms=ms)
        if self.reranker is None:
            raise ValueError("Retriever built without a reranker")
        t = time.perf_counter()
        reranked = self.reranker.rerank(question, hits)
        lap("rerank", t)
        return Retrieval(reranked[:k], before_rerank=hits, ms=ms)
