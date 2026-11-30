"""Chunk vectors: bge-m3 dense + sparse, computed once and kept on disk.

bge-m3 gives both vectors in one forward pass: the dense vector is the normalised CLS
embedding (meaning), the sparse vector is one learned weight per token of the text
(lexical match, like BM25 but learned). FlagEmbedding loads the sparse head, which plain
`transformers` does not.

What is embedded is `Chunk.embedding_text()`: the context line, a newline, the text.
Vectors are kept on disk per strategy (ChunkVectorStore), keyed by a hash of the model
name and that exact text, so a rerun computes vectors only for new or changed chunks.
"""

import hashlib
import logging
import os
import random
import time
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import torch
from FlagEmbedding import BGEM3FlagModel

from reglens.ingestion.chunking import Chunk

logger = logging.getLogger(__name__)

SparseVector = dict[int, float]  # token id -> weight (only tokens with a weight > 0)


def text_key(model_name: str, text: str) -> str:
    """A vector is reused only for the same model and the exact same text."""
    return hashlib.sha256(f"{model_name}\n{text}".encode()).hexdigest()


@dataclass
class ChunkVectors:
    """Vectors of a list of chunks, row i = chunk i."""

    chunk_ids: list[str]
    dense: torch.Tensor  # (n, 1024) float32, L2-normalised
    sparse: list[SparseVector]


class ChunkVectorStore:
    """One file per strategy: `<strategy>.pt` with chunk ids, text keys, vectors and the
    chunking run they come from (semantic threshold of run.json, model, max length).

    `save` writes the vectors of the current chunks only, so the file never keeps a
    vector of a chunk that no longer exists."""

    def __init__(self, folder: Path, strategy: str, model_name: str) -> None:
        self.path = folder / f"{strategy}.pt"
        self.model_name = model_name
        self.by_key: dict[str, tuple[torch.Tensor, SparseVector]] = {}
        self.meta: dict[str, Any] = {}
        if self.path.exists():
            saved = torch.load(self.path, weights_only=True)
            self.meta = saved["meta"]
            if self.meta.get("model") == model_name:
                for key, dense, sparse in zip(saved["text_keys"], saved["dense"],
                                              saved["sparse"], strict=True):  # fmt: skip
                    self.by_key[key] = (dense, {int(t): float(w) for t, w in sparse.items()})
        self.loaded = len(self.by_key)

    def get(self, text: str) -> tuple[torch.Tensor, SparseVector] | None:
        return self.by_key.get(text_key(self.model_name, text))

    def put(self, text: str, dense: torch.Tensor, sparse: SparseVector) -> None:
        self.by_key[text_key(self.model_name, text)] = (dense, sparse)

    def save(self, chunks: Sequence[Chunk], meta: dict[str, Any]) -> None:
        """Write the vectors of `chunks` (all must be in the store), written aside first."""
        keys = [text_key(self.model_name, c.embedding_text()) for c in chunks]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        content: dict[str, Any] = {
            "meta": {**meta, "model": self.model_name, "count": len(keys)},
            "chunk_ids": [c.chunk_id for c in chunks],
            "text_keys": keys,
            "dense": torch.stack([self.by_key[k][0] for k in keys]),
            "sparse": [self.by_key[k][1] for k in keys],
        }
        torch.save(content, tmp)
        tmp.replace(self.path)
        self.meta = meta
        logger.info("chunk vectors: %d saved to %s", len(keys), self.path)

    def vectors(self, chunks: Sequence[Chunk]) -> ChunkVectors:
        """Vectors of `chunks`, in order (all must be in the store)."""
        rows = [self.by_key[text_key(self.model_name, c.embedding_text())] for c in chunks]
        return ChunkVectors(chunk_ids=[c.chunk_id for c in chunks],
                            dense=torch.stack([r[0] for r in rows]),
                            sparse=[r[1] for r in rows])  # fmt: skip


def token_budget_batches(lengths: Sequence[int], budget: int) -> list[list[int]]:
    """Group text indices, sorted by length, so that (texts in a batch) x (longest text)
    stays under `budget` tokens. Similar lengths share a batch, so little padding is
    computed; long texts get small batches, which bounds memory."""
    order = sorted(range(len(lengths)), key=lambda i: lengths[i])
    batches: list[list[int]] = []
    current: list[int] = []
    for i in order:
        if current and (len(current) + 1) * max(lengths[i], 1) > budget:
            batches.append(current)
            current = []
        current.append(i)
    if current:
        batches.append(current)
    return batches


def stratified_sample(chunks: Sequence[Chunk], n: int, seed: int) -> list[Chunk]:
    """About `n` chunks, each (type_doc, langue) group in proportion to its size, at least
    one per group, so the timing covers every kind of text."""
    groups: dict[tuple[str, str], list[Chunk]] = defaultdict(list)
    for c in chunks:
        groups[(c.type_doc, c.langue)].append(c)
    rng = random.Random(seed)
    sample: list[Chunk] = []
    for key in sorted(groups):
        members = groups[key]
        k = min(len(members), max(1, round(n * len(members) / len(chunks))))
        sample += rng.sample(members, k)
    return sample


@dataclass
class EncodeStats:
    computed: int = 0
    reused: int = 0
    tokens: int = 0  # tokens of the computed texts (with special tokens)
    truncated: int = 0  # texts longer than max_length (should stay 0)
    seconds: float = 0.0
    batches: list[float] = field(default_factory=list)  # seconds per batch


class ChunkEncoder:
    """bge-m3 through FlagEmbedding, on CPU, in token-budget batches."""

    def __init__(self, model_name: str, *, max_length: int, token_budget: int,
                 threads: int | None = None) -> None:  # fmt: skip
        torch.set_num_threads(threads or os.cpu_count() or 4)
        t0 = time.perf_counter()
        # fp16 is only faster on GPU; on CPU float32 is the safe choice.
        self.model: Any = BGEM3FlagModel(model_name, use_fp16=False, devices="cpu")
        self.load_seconds = time.perf_counter() - t0
        self.model_name = model_name
        self.max_length = max_length
        self.token_budget = token_budget

    def count(self, texts: Sequence[str]) -> list[int]:
        """Tokens per text, with the special tokens the model adds."""
        if not texts:
            return []  # the tokenizer fails on an empty batch
        enc = self.model.tokenizer(list(texts), add_special_tokens=True, verbose=False)
        return [len(ids) for ids in enc["input_ids"]]

    def encode_query(self, text: str) -> tuple[list[float], SparseVector]:
        """Dense and sparse vectors of one question (no instruction prefix for bge-m3)."""
        out = self.model.encode([text], batch_size=1, max_length=self.max_length,
                                return_dense=True, return_sparse=True,
                                return_colbert_vecs=False)  # fmt: skip
        dense = torch.nn.functional.normalize(
            torch.as_tensor(out["dense_vecs"], dtype=torch.float32).reshape(-1), dim=0
        )
        weights = out["lexical_weights"][0]
        return dense.tolist(), {int(t): float(w) for t, w in weights.items()}

    def fill(self, store: ChunkVectorStore, chunks: Sequence[Chunk]) -> EncodeStats:
        """Compute the vectors missing from `store` for `chunks` (each distinct text once)."""
        stats = EncodeStats()
        todo = list(dict.fromkeys(c.embedding_text() for c in chunks if
                                  store.get(c.embedding_text()) is None))  # fmt: skip
        stats.reused = len(chunks) - len(todo)
        lengths = self.count(todo)
        stats.tokens = sum(min(n, self.max_length) for n in lengths)
        stats.truncated = sum(n > self.max_length for n in lengths)
        if stats.truncated:
            logger.warning("%d texts longer than %d tokens are truncated",
                           stats.truncated, self.max_length)  # fmt: skip
        batches = token_budget_batches(lengths, self.token_budget)
        for b, batch in enumerate(batches, 1):
            texts = [todo[i] for i in batch]
            t0 = time.perf_counter()
            out = self.model.encode(texts, batch_size=len(texts), max_length=self.max_length,
                                    return_dense=True, return_sparse=True,
                                    return_colbert_vecs=False)  # fmt: skip
            seconds = time.perf_counter() - t0
            stats.batches.append(seconds)
            stats.seconds += seconds
            dense = torch.nn.functional.normalize(
                torch.as_tensor(out["dense_vecs"], dtype=torch.float32).reshape(len(texts), -1),
                dim=-1,
            )
            for text, vec, weights in zip(texts, dense, out["lexical_weights"], strict=True):
                store.put(text, vec.clone(), {int(t): float(w) for t, w in weights.items()})
            stats.computed += len(texts)
            if b % 20 == 0 or b == len(batches):
                logger.info("embedded %d / %d texts (%.0f s)", stats.computed, len(todo),
                            stats.seconds)  # fmt: skip
        return stats
