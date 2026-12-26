"""Exact-match answer cache of the API: the same question, asked again, gets the stored
answer without retrieval, reranking or the LLM.

A wrong hit (an answer about Art. 20 given to a question about Art. 19) is worse than a
miss, so a hit needs the same key, and the key is built from:

- the exact part: the language; the acts named ("DORA" and "Regulation (EU) 2022/2554"
  are the same act); the record ids (INC-, PRV-, POL-, BU-); every number with its
  paragraph and point ("19(4)(b)"), date, time, month next to a number and annex numeral;
  and the version of what makes an answer (prompt hash, generator model, pipeline
  settings, corpus);
- the normalized masked question: lowercase, punctuation removed, spaces collapsed, and
  "Art." / "Art" / "Article" (and "Arts." / "Articles") written the same way. Only these
  differences in writing hit; a reworded question misses.

Semantic matching (a similarity threshold on the question's dense vector) was measured
and rejected: one word changed in a long question barely moves its vector, and held-out
pairs such as DPIA -> FRIA got a hit (results/EXPERIMENTS.md, "Answer cache").

An entry holds masked data only: the masked question and the checked answer as it was sent
(text, sources with their passages from the masked corpus, refused_by, grounded,
pii_masked); never latencies or errors. It expires after `cache_ttl_seconds`. A new
prompt, model, pipeline setting or corpus changes every key, so older entries are no
longer reached and expire on their own.

Redis is optional: every call has a time limit and never raises. After a failure the cache
answers "off" for `cache_retry_seconds` (no call at all) and questions go through the
pipeline.
"""

import asyncio
import hashlib
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol, TypeVar

from pydantic import BaseModel
from redis.asyncio import Redis

from reglens.api.schemas import STRICT, SourceItem
from reglens.config import Settings
from reglens.generation.answer import PROMPT_HASH
from reglens.ingestion.chunking import MAIN_STRATEGY
from reglens.text_facts import MONTHS, normalise

logger = logging.getLogger("reglens.api.cache")

State = Literal["hit", "miss", "off"]
T = TypeVar("T")

# ---------- the key ----------

_IDS = re.compile(r"\b(?:INC-\d{4}|PRV-\d{3}|POL-\d{3}|BU-[A-Z]{3})\b", re.IGNORECASE)
# Old-style act numbers ("Directive 2009/110/EC"): the type suffix is dropped, so the act
# number matches its alias ("2009/110").
_OLD_STYLE = re.compile(r"\b(\d{2,4}/\d{1,4})/(?:EU|UE|EC|CE|EEC|CEE)\b")
# A number with its joined parts ("2026-01-15", "14:30", "0.5") and its paragraph and
# point ("19(4)(b)"), so that "Art. 4(3)" and "Art. 3(4)" differ.
_NUMBER = re.compile(r"\d+(?:[./:-]\d+)*(?:\s?\((?:\d+|[a-z]{1,4})\))*")
_ANNEX = re.compile(r"\bannexe?s?\s+([ivx]+)\b")
# A month next to a number ("15 january", "march 2025"); a month word alone ("may") is not.
_M = "|".join(sorted(MONTHS, key=len, reverse=True))
_MONTH = re.compile(rf"\d\s+({_M})\b|\b({_M})\s+\d")
# Abbreviations of "article(s)", lowercase: "arts." -> "articles", "art." -> "article".
_ARTS = re.compile(r"\barts\b\.?")
_ART = re.compile(r"\bart\b\.?")
_PUNCTUATION = re.compile(r"[^\w\s]")

# Settings that change the answer to a question (with the prompt and the corpus).
PIPELINE_FIELDS = (
    "embedding_model", "embedding_max_length", "search_candidates", "rerank_general",
    "rerank_regulation", "rerank_max_pinned", "rrf_k", "reranker_model",
    "reranker_max_length", "reranker_int8", "answer_top_k", "answer_max_per_doc",
    "incident_rule_major", "incident_rule_non_major", "incident_policy_topic",
    "incident_policy_section", "context_budget_tokens", "follow_citations",
    "generator_model", "generator_providers", "llm_temperature", "generator_max_tokens",
)  # fmt: skip


def corpus_version(settings: Settings) -> str:
    """`settings.corpus_version`, or a hash of the chunk files of the main strategy (the
    indexed text). Raises FileNotFoundError when neither exists."""
    if settings.corpus_version:
        return settings.corpus_version
    files = sorted((settings.processed_dir / "chunks" / MAIN_STRATEGY).glob("*.jsonl"))
    if not files:
        raise FileNotFoundError("no chunk files to version the corpus")
    h = hashlib.sha256()
    for f in files:
        h.update(f.name.encode())
        h.update(f.read_bytes())
    return h.hexdigest()[:16]


def answer_version(settings: Settings, corpus: str, prompt_hash: str = PROMPT_HASH) -> str:
    """One hash of everything besides the question that makes an answer."""
    fields = {f: getattr(settings, f) for f in PIPELINE_FIELDS}
    blob = json.dumps({"prompt": prompt_hash, "corpus": corpus, **fields}, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def normalized_question(question: str) -> str:
    """Lowercase, "art." / "arts." written out, punctuation removed, spaces collapsed:
    "Art. 19(4)?" and "article 19 (4)" give "article 19 4"."""
    text = question.lower()
    text = _ARTS.sub("articles ", text)
    text = _ART.sub("article ", text)
    return " ".join(_PUNCTUATION.sub(" ", text).split())


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:32]


class ExactKey:
    """The cache key of a (masked) question."""

    def __init__(self, aliases: dict[str, str], version: str) -> None:
        self.version = version
        # longest alias first, so "RTS 2025/301" is taken before "2025/301"
        self.acts = [(re.compile(rf"(?<![\w/]){re.escape(a)}(?![\w/])", re.IGNORECASE), doc)
                     for a, doc in sorted(aliases.items(), key=lambda x: -len(x[0]))]  # fmt: skip

    def parts(self, question: str, language: str) -> dict[str, list[str]]:
        """The exact part, readable (tests and the calibration report)."""
        text = question
        ids = sorted({i.upper() for i in _IDS.findall(text)})
        text = _IDS.sub(" ", text)
        text = _OLD_STYLE.sub(r"\1", text)
        acts: set[str] = set()
        for pattern, doc in self.acts:  # an act number goes to its act, not to the numbers
            if pattern.search(text):
                acts.add(doc)
                text = pattern.sub(" ", text)
        norm = normalise(text)
        numbers = {re.sub(r"\s", "", n) for n in _NUMBER.findall(norm)}
        numbers |= {f"annex:{n}" for n in _ANNEX.findall(norm)}
        numbers |= {f"month:{MONTHS[a or b]}" for a, b in _MONTH.findall(norm)}
        return {"language": [language], "acts": sorted(acts), "ids": ids,
                "numbers": sorted(numbers)}  # fmt: skip

    def exact_part(self, question: str, language: str) -> str:
        """Hash of the exact part and the version (without the question's wording)."""
        return _hash({**self.parts(question, language), "version": self.version})

    def __call__(self, question: str, language: str) -> str:
        """The full key: the exact part and the normalized question."""
        return _hash({**self.parts(question, language), "version": self.version,
                      "question": normalized_question(question)})  # fmt: skip


# ---------- stored answers ----------


class StoredAnswer(BaseModel):
    """The checked answer as it was sent: what a hit sends again."""

    model_config = STRICT
    text: str
    sources: list[SourceItem]
    refused_by: Literal["model", "guard"] | None
    grounded: bool | None
    pii_masked: dict[str, int]


@dataclass(frozen=True)
class Lookup:
    state: State
    answer: StoredAnswer | None = None
    age_s: float | None = None  # of the entry, on a hit


class AnswerCache(Protocol):
    """What the API service needs from a cache (ExactCache, or a stand-in in tests)."""

    def key(self, question: str, language: str) -> str: ...

    async def lookup(self, key: str) -> Lookup: ...

    async def store(self, key: str, question: str, answer: StoredAnswer) -> bool: ...

    async def reachable(self) -> bool: ...

    async def aclose(self) -> None: ...


class ExactCache:
    """The cache on Redis: one string per entry, `cache_prefix` + key, holding the masked
    question, the answer and its creation time as JSON, with the TTL set by Redis."""

    def __init__(self, redis: Any, settings: Settings, key: ExactKey) -> None:
        self.redis = redis
        self._key = key
        self.prefix = settings.cache_prefix
        self.ttl = settings.cache_ttl_seconds
        self.timeout = settings.cache_timeout_seconds
        self.retry = settings.cache_retry_seconds
        self._down_until = 0.0  # monotonic time before which Redis is not called

    def key(self, question: str, language: str) -> str:
        return self._key(question, language)

    async def _guarded(self, what: str, call: Callable[[], Awaitable[T]]) -> tuple[bool, T | None]:
        """(True, the call's result), or (False, None) when Redis is down or failed; never
        raises."""
        if time.monotonic() < self._down_until:
            return False, None
        try:
            return True, await asyncio.wait_for(call(), self.timeout)
        except Exception as e:  # the API answers without the cache
            logger.warning("cache %s failed: %s; cache off for %g s", what, type(e).__name__,
                           self.retry)  # fmt: skip
            self._down_until = time.monotonic() + self.retry
            return False, None

    async def lookup(self, key: str) -> Lookup:
        ok, raw = await self._guarded("lookup", lambda: self.redis.get(self.prefix + key))
        if not ok:
            return Lookup("off")
        if raw is None:
            return Lookup("miss")
        try:
            entry = json.loads(raw)
            answer = StoredAnswer.model_validate(entry["answer"])
        except (ValueError, KeyError, TypeError):
            logger.warning("cache entry unreadable: treated as a miss")
            return Lookup("miss")
        return Lookup("hit", answer, round(time.time() - float(entry["created"]), 1))

    async def store(self, key: str, question: str, answer: StoredAnswer) -> bool:
        """Store (or replace) the entry of this key; True when written."""
        value = json.dumps({"question": question, "answer": answer.model_dump(),
                            "created": time.time()})  # fmt: skip
        name = self.prefix + key
        ok, _ = await self._guarded("store", lambda: self.redis.set(name, value, ex=self.ttl))
        return ok

    async def reachable(self) -> bool:
        """For /api/v1/health (information only)."""
        try:
            return bool(await asyncio.wait_for(self.redis.ping(), self.timeout))
        except Exception:
            return False

    async def aclose(self) -> None:
        try:
            await self.redis.aclose()
        except Exception as e:
            logger.warning("cache close failed: %s", type(e).__name__)


def cache_from_settings(settings: Settings, aliases: dict[str, str]) -> ExactCache | None:
    """The cache, or None when it is turned off or the corpus has no version."""
    if not settings.cache_enabled:
        logger.info("cache off (CACHE_ENABLED=false)")
        return None
    try:
        corpus = corpus_version(settings)
    except OSError as e:
        logger.warning("cache off: corpus version unknown (%s)", type(e).__name__)
        return None
    redis = Redis.from_url(settings.redis_url, socket_timeout=settings.cache_timeout_seconds,
                           socket_connect_timeout=settings.cache_timeout_seconds)  # fmt: skip
    version = answer_version(settings, corpus)
    logger.info("cache on, exact match (corpus %s, version %s)", corpus, version)
    return ExactCache(redis, settings, ExactKey(aliases, version))
