"""Cross-encoder reranking with bge-reranker-v2-m3 (CPU).

A bi-encoder (bge-m3) embeds the question and each chunk separately; a cross-encoder
reads the question and one chunk together, which is slower but judges relevance
better. It is applied only to the ~20 candidates of the hybrid search. Scores are
passed through a sigmoid (0 to 1). They measure topical relevance, not whether the
sources answer the question, so they order candidates and decide no refusal.
"""

import os
import time
from dataclasses import replace
from typing import Any

import torch
from FlagEmbedding import FlagReranker

from reglens.retrieval.search import Hit, by_score


class Reranker:
    def __init__(self, model_name: str, *, max_length: int, batch_size: int,
                 int8: bool = False, threads: int | None = None) -> None:  # fmt: skip
        torch.set_num_threads(threads or os.cpu_count() or 4)
        t0 = time.perf_counter()
        self.model: Any = FlagReranker(model_name, use_fp16=False, devices="cpu")
        if int8:
            # torch ships this function without type hints.
            self.model.model = torch.ao.quantization.quantize_dynamic(  # type: ignore[no-untyped-call]
                self.model.model, {torch.nn.Linear}, dtype=torch.qint8
            )
        self.max_length = max_length
        self.batch_size = batch_size
        self.int8 = int8
        # The first call is much slower (memory allocation, kernel choice): pay it here,
        # so the first question is timed like the others.
        self.model.compute_score([["warm-up", "warm-up"]], max_length=32)
        self.load_seconds = time.perf_counter() - t0

    def rerank(self, question: str, hits: list[Hit]) -> list[Hit]:
        """The hits ordered by reranker score (the score replaces the fusion score), exact
        ties by chunk id."""
        if not hits:
            return []
        scores = self.model.compute_score([[question, h.text] for h in hits],
                                          batch_size=self.batch_size,
                                          max_length=self.max_length, normalize=True)  # fmt: skip
        if isinstance(scores, float):
            scores = [scores]
        rescored = [replace(h, score=float(s)) for h, s in zip(hits, scores, strict=True)]
        return by_score(rescored)
