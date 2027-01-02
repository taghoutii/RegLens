"""One question through the pipeline, as API events (verify, then stream).

The question is masked first (reglens/api/pii_guard.py): retrieval, the LLM, the trace
and the logs only ever see the masked question. With the cache on (reglens/api/cache.py,
exact match), the masked question is looked up right after masking, on the event loop:
a hit sends the stored answer again (status, sources, answer, done) without waiting for
the pipeline worker and with no retrieval or LLM call. A question in which personal data
was masked is neither looked up nor stored: two different names both read "<PERSON>". On
a miss the checked answer (or refusal) is stored before `done`. The pipeline runs unchanged
(reglens/generation/pipeline.py, then answer.complete with the output PII guard and the
grounding check). The CPU-heavy part (embedding, search, reranking, source choice) runs in
a one-worker thread pool, so it never blocks the event loop and questions queue for the
CPU instead of competing for it; the LLM call is already asynchronous. Nothing is
streamed before the answer has passed both checks: then the sources, the checked answer in
chunks and `done`. A refusal (from the model or the check) follows the same path. A
timeout or any error becomes one `error` event; the logs name the error type only, never
the question. A timed-out thread cannot be stopped: it finishes in the background, and the
next question waits for it.

With conversation history (`history` in the request): every earlier question and answer
is masked first, exactly like the question. The follow-up is then rewritten by the
generator into a question that stands on its own (reglens/generation/rewrite.py) and that
rewrite is used for retrieval and source choice only, never as the question: the prompt
gets the wording the person typed, with the earlier turns as chat messages before it. A
failed or unusable rewrite falls back to the question as asked, so a conversation still
answers. The cache is off for the whole request, because its key is built from the
question alone and a follow-up's words ("and the deadlines?") say nothing about which
conversation they belong to.

Tracing (when on): one trace per question, with the same spans as the evaluation. The
work runs in its own task, so the trace never stays open across a `yield` of the stream;
the pipeline thread gets a copy of the task's context, so its spans join the trace.
Tracing calls never raise (reglens/observability/tracing.py) and send in the background.
With the cache on, the trace has a `cache_lookup` span and a `cache_hit` score (1 or 0),
so the live hit rate can be read in Langfuse.
"""

import asyncio
import contextvars
import logging
import re
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Literal

import yaml

from reglens import aggregation
from reglens.api.cache import AnswerCache, State, StoredAnswer, cache_from_settings
from reglens.api.pii_guard import Masked, MaskedTurns, PiiGuard
from reglens.api.schemas import (
    AggregationEvent,
    AnswerEvent,
    AskRequest,
    DoneEvent,
    ErrorEvent,
    Event,
    SourceItem,
    SourcesEvent,
    Stage,
    StatusEvent,
)
from reglens.api.spend import cap_from_settings
from reglens.config import Settings
from reglens.evaluation.golden_set import load as load_golden
from reglens.generation.answer import EXCERPT, PROMPT_HASH, Answer, Prepared, Source, complete
from reglens.generation.openrouter import BudgetExceededError, LLMError, client_from_settings
from reglens.generation.pipeline import guard_aliases, prepare_question
from reglens.generation.rewrite import standalone
from reglens.ingestion.embedding import SparseVector
from reglens.ingestion.pii import PiiMasker
from reglens.observability import tracing
from reglens.retrieval.retriever import Retrieval, Retriever
from reglens.retrieval.router import AGGREGATION, Router, group_examples

logger = logging.getLogger("reglens.api")


@dataclass(frozen=True)
class Question:
    """The masked question, as the pipeline receives it."""

    question: str
    language: str
    # The text to retrieve and choose sources with: a follow-up rewritten to stand on its
    # own, or "" for the question itself. The prompt always gets `question`.
    search: str = ""
    # Earlier (question, answer) turns, masked, oldest first.
    history: tuple[tuple[str, str], ...] = ()
    # The dense and sparse vectors of this question, when something has already computed
    # them. The API routes on the dense vector before it searches, so without this the same
    # question would be embedded twice and every question would pay for the routing of the
    # few that are counts. Derived from `question`, so carrying it here is a memo, not state.
    vectors: "Vectors | None" = None


Vectors = tuple[list[float], SparseVector]
PrepareFn = Callable[[Question], tuple[Retrieval, Prepared]]
# (question, language) -> (a count when it is a counting question, the vectors it was
# embedded into). The language picks the wording of the answer, as it does everywhere else.
# The vectors come back whatever the answer: the retrieval route reuses them instead of
# embedding the same question twice.
CountFn = Callable[[str, str], tuple["Counted | None", Vectors]]
CompleteFn = Callable[[Prepared], Awaitable[Answer]]
MaskFn = Callable[[str, str], Awaitable[Masked]]  # (question, language) -> masked
# (masked question, masked history) -> the question rewritten to stand on its own
RewriteFn = Callable[[str, list[tuple[str, str]]], Awaitable[str]]
# (turns, language) -> the turns masked, and the counts over all of them
MaskTurnsFn = Callable[[list[tuple[str, str]], str], Awaitable[MaskedTurns]]


@dataclass
class Counted:
    """A counting question, answered from the records: the number and what it counted."""

    record: str
    criteria: dict[str, str | bool]
    count: int
    matched: list[str]
    total_rows: int
    text: str  # the answer sentence, written from a template and never by a model


@dataclass(frozen=True)
class Reply:
    answer: StoredAnswer  # the checked answer, as sent
    # milliseconds per stage ("generate": the LLM call, output PII guard, grounding check)
    ms: dict[str, float]
    cache: State
    # Set when the counting route answered; the retrieval route leaves it None.
    counted: Counted | None = None


def source_ref(s: Source) -> str:
    """The act and article of a regulation source, or the id of a record or policy section."""
    doc, _, unit = s.parent_id.partition("#")
    if doc in ("incident_log", "register"):
        return unit  # INC-0010, PRV-003
    if doc.startswith("POL-"):
        return f"{doc}, section {unit.removeprefix('s')}"
    return s.title.removesuffix(EXCERPT)  # "DORA, Art. 19"


def answer_chunks(text: str, words: int) -> list[str]:
    """The text in pieces of `words` words (each with its following spaces); joined, they
    give the text back exactly."""
    lead = text[: len(text) - len(text.lstrip())]
    parts = re.findall(r"\S+\s*", text)
    chunks = ["".join(parts[i : i + words]) for i in range(0, len(parts), words)]
    if chunks:
        chunks[0] = lead + chunks[0]
    return chunks or ([text] if text else [])


def checked(result: Answer) -> StoredAnswer:
    """The answer as the client receives it (and as the cache stores it)."""
    refused_by: Literal["model", "guard"] | None = None
    if result.refused_by in ("model", "guard"):
        refused_by = "model" if result.refused_by == "model" else "guard"
    # the grounding check runs only on an answer, not on a model refusal
    grounded = None if refused_by == "model" else refused_by is None
    sources = [SourceItem(label=s.label, id=s.parent_id, title=s.title, ref=source_ref(s),
                          text=s.text, excerpt=s.title.endswith(EXCERPT))
               for s in result.sources]  # fmt: skip
    return StoredAnswer(text=result.text, sources=sources, refused_by=refused_by,
                        grounded=grounded, pii_masked=result.pii_masked)  # fmt: skip


def error_message(e: BaseException, timeout: float) -> str:
    """A short message for the client; details stay in the server log."""
    if isinstance(e, TimeoutError):
        return f"No answer within {timeout:g} s. Try again later."
    if isinstance(e, BudgetExceededError):
        return "The service has reached its spending limit."
    if isinstance(e, LLMError):
        return "The language model could not be reached."
    return "Internal error."


class AskService:
    def __init__(self, prepare: PrepareFn, complete: CompleteFn, mask: MaskFn,
                 qdrant_ok: Callable[[], bool], settings: Settings,
                 close: Callable[[], Awaitable[None]] | None = None,
                 cache: AnswerCache | None = None, mask_turns: MaskTurnsFn | None = None,
                 rewrite: RewriteFn | None = None,
                 count: CountFn | None = None) -> None:  # fmt: skip
        self.prepare = prepare
        self.count = count
        self.complete = complete
        self.mask = mask
        self.mask_turns = mask_turns
        self.rewrite = rewrite
        self.cache = cache
        self.qdrant_ok = qdrant_ok
        self.timeout = settings.api_timeout_seconds
        self.chunk_words = settings.api_answer_chunk_words
        self.health_timeout = settings.api_health_timeout_seconds
        self.flush_timeout = settings.api_tracing_flush_seconds
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pipeline")
        self._close = close

    async def ask(self, req: AskRequest) -> AsyncIterator[Event]:
        """status (retrieve) -> status (generate) -> sources -> answer chunks -> done, or
        an error event at any point (then the stream ends)."""
        loop = asyncio.get_running_loop()
        t0 = time.perf_counter()
        deadline = loop.time() + self.timeout
        stage: Stage = "retrieve"
        yield StatusEvent(stage=stage)
        generating = asyncio.Event()
        work = asyncio.create_task(self.answer(req, generating))
        waiting = asyncio.create_task(generating.wait())
        try:
            await asyncio.wait({work, waiting}, timeout=max(deadline - loop.time(), 0),
                               return_when=asyncio.FIRST_COMPLETED)  # fmt: skip
            if generating.is_set():
                stage = "generate"
                yield StatusEvent(stage=stage)
                await asyncio.wait({work}, timeout=max(deadline - loop.time(), 0))
            if not work.done():
                raise TimeoutError
            reply = work.result()
        except Exception as e:
            logger.error("question failed during %s: %s", stage, type(e).__name__)
            yield ErrorEvent(message=error_message(e, self.timeout))
            return
        finally:
            waiting.cancel()
            work.cancel()  # does nothing once the work is done
        a = reply.answer
        if reply.counted is not None:
            c = reply.counted
            yield AggregationEvent(record=c.record, count=c.count, criteria=c.criteria,
                                   matched=c.matched, total_rows=c.total_rows)  # fmt: skip
        yield SourcesEvent(sources=a.sources)
        for chunk in answer_chunks(a.text, self.chunk_words):
            yield AnswerEvent(text=chunk)
        latency = {**reply.ms, "total": round((time.perf_counter() - t0) * 1000, 1)}
        route = "aggregation" if reply.counted is not None else "retrieval"
        yield DoneEvent(refused_by=a.refused_by, grounded=a.grounded, pii_masked=a.pii_masked,
                        cache=reply.cache, latency_ms=latency,
                        route=route if self.count is not None else None)  # fmt: skip

    async def answer(self, req: AskRequest, generating: asyncio.Event) -> Reply:
        """The work behind one question, in one trace when tracing is on: mask the
        question, look it up in the cache (when on), else prepare (pipeline thread),
        generate and store; `generating` is set when the LLM stage starts."""
        loop = asyncio.get_running_loop()
        metadata = {"run": "api", "language": req.language, "prompt_hash": PROMPT_HASH,
                    "history_turns": str(len(req.history))}  # fmt: skip
        ms: dict[str, float] = {}

        def lap(stage: str, t0: float) -> None:
            ms[stage] = round((time.perf_counter() - t0) * 1000, 1)

        with tracing.trace("question", metadata=metadata) as root:
            t = time.perf_counter()
            with tracing.span("mask_question") as obs:
                text, counts = await self.mask(req.question, req.language)
                obs.update(output={"masked": counts})  # counts only, never the spans
            lap("mask", t)
            history: list[tuple[str, str]] = []
            if req.history and self.mask_turns is not None:
                t = time.perf_counter()
                with tracing.span("mask_history") as obs:
                    history, hcounts = await self.mask_turns(
                        [(turn.question, turn.answer) for turn in req.history], req.language
                    )
                    obs.update(output={"masked": hcounts, "turns": len(history)})
                lap("mask_history", t)
            root.update(input=text)  # the masked question only
            search = ""
            if history and self.rewrite is not None:
                t = time.perf_counter()
                with tracing.span("rewrite") as obs:
                    rewritten = await self.rewrite(text, history)
                    obs.update(output=rewritten)  # masked already, like the question
                lap("rewrite", t)
                search = "" if rewritten == text else rewritten
            ctx = contextvars.copy_context()  # the open trace, for the pipeline's spans
            state: State = "off"
            key = ""
            # Is this a count? Decided before the cache is consulted: the query is faster
            # than a Redis round trip, and a cached count would outlive the records it came
            # from. `self.count` embeds the question and hands the vectors back, so the
            # retrieval route below embeds nothing a second time.
            vectors = None
            if self.count is not None:
                t = time.perf_counter()
                with tracing.span("route") as obs:
                    counted, vectors = await loop.run_in_executor(
                        self.executor, ctx.run, self.count, text, req.language
                    )
                    obs.update(output={"route": "aggregation" if counted else "retrieval"})
                lap("route", t)
                if counted is not None:
                    # No sources, no LLM call, no grounding check: the number was computed,
                    # not asserted, and the sentence around it comes from a template.
                    answered = StoredAnswer(text=counted.text, sources=[], refused_by=None,
                                            grounded=True, pii_masked={})  # fmt: skip
                    root.update(output=counted.text)
                    self.record(root, state)
                    return Reply(answered, ms, state, counted)
            # No history: the cache key is built from the question alone (reglens/api/
            # cache.py, ExactKey.parts), so a follow-up such as "and the deadlines?" would
            # match the same words in any other conversation and be answered from it.
            if self.cache is not None and not counts and not history:
                t = time.perf_counter()
                key = self.cache.key(text, req.language)
                with tracing.span("cache_lookup") as obs:
                    found = await self.cache.lookup(key)
                    obs.update(output={"state": found.state})
                lap("cache_lookup", t)
                state = found.state
                if found.answer is not None:
                    self.record(root, "hit")
                    root.update(output=found.answer.text)
                    return Reply(found.answer, ms, "hit")
            asked = Question(text, req.language, search, tuple(history), vectors)
            retrieval, prepared = await loop.run_in_executor(
                self.executor, ctx.run, self.prepare, asked
            )
            ms.update(retrieval.ms)
            generating.set()
            t = time.perf_counter()
            result = await self.complete(prepared)
            ms.update(result.ms)
            lap("generate", t)
            answer = checked(result)
            root.update(output=result.text)
            if state == "miss" and self.cache is not None:
                t = time.perf_counter()
                await self.cache.store(key, text, answer)  # never raises
                lap("cache_store", t)
            self.record(root, state)
        return Reply(answer, ms, state)

    def record(self, root: tracing.Observation, state: State) -> None:
        """The cache state on the trace, and the cache_hit score when the cache is on."""
        root.update(metadata={"cache": state})
        if self.cache is not None:
            tracing.score_trace("cache_hit", 1.0 if state == "hit" else 0.0)

    async def qdrant_reachable(self) -> bool:
        """Checked in the default thread pool, not behind a running question."""
        try:
            return await asyncio.wait_for(asyncio.to_thread(self.qdrant_ok),
                                          self.health_timeout)  # fmt: skip
        except Exception as e:
            logger.warning("Qdrant check failed: %s", type(e).__name__)
            return False

    async def cache_reachable(self) -> bool:
        return self.cache is not None and await self.cache.reachable()

    async def aclose(self) -> None:
        self.executor.shutdown(wait=False, cancel_futures=True)
        if self.cache is not None:
            await self.cache.aclose()
        if self._close is not None:
            await self._close()
        if tracing.enabled():  # send what is buffered, for a bounded time
            # a daemon thread: a stuck flush can neither hold the shutdown nor the process
            flush = threading.Thread(target=tracing.flush, name="trace-flush", daemon=True)
            flush.start()
            await asyncio.to_thread(flush.join, self.flush_timeout)
            if flush.is_alive():
                logger.warning("tracing: flush not finished within %g s", self.flush_timeout)


def start_tracing(settings: Settings) -> bool:
    """Tracing on when API_TRACING is true and both Langfuse keys are set."""
    on = settings.api_tracing and tracing.init(settings)
    logger.info("tracing %s", "on (masked questions)" if on else "off")
    return on


def build_counter(settings: Settings, encode: Callable[[str], Vectors]) -> CountFn | None:
    """The counting route, or None when it cannot be built (the API then runs as before).

    Missing files are not an error here. `data/processed/aggregation.json` and the golden set
    may be absent from an image built without them, and a question should still be answered
    the way it always was rather than the service refusing to start over a route that only
    some questions take.

    The router's examples are the dev half of the golden set - whose `category` is the route
    name - plus the hand-written counting examples. The test half is never read, here or
    anywhere else.
    """
    if not settings.router_enabled:
        return None
    try:
        records = aggregation.load(aggregation.export_path(settings.data_dir))
        golden = settings.data_dir / "golden_set"
        dev = [(q.category, q.question) for q in load_golden(golden / "questions.yaml")
               if q.split == "dev"]  # fmt: skip
        extra = yaml.safe_load((golden / "aggregation.yaml").read_text(encoding="utf-8"))
        examples = group_examples(dev, {AGGREGATION: extra["examples"]})
        router = Router.build(examples, encode=lambda text: encode(text)[0])
        conn = aggregation.build(records)
    except (OSError, KeyError, ValueError) as e:
        logger.warning("the counting route is off: %s", type(e).__name__)
        return None
    logger.info(
        "counting route ready: %s",
        ", ".join(f"{r} {len(rows)}" for r, rows in sorted(records.items())),
    )

    def count(text: str, language: str) -> tuple[Counted | None, Vectors]:
        vectors = encode(text)
        decision = router.decide(vectors[0])
        if decision.route != AGGREGATION:
            return None, vectors
        # The router only says "this asks for a count". What to count is resolved from the
        # records' own values, and an unresolvable question falls back to retrieval rather
        # than being answered with a guessed tally.
        resolved = aggregation.resolve(text, records)
        if resolved is None:
            logger.info("routed to counting but not resolvable: falling back to retrieval")
            return None, vectors
        n, matched, total = aggregation.count(conn, resolved.record, resolved.criteria)
        sentence = aggregation.sentence(n, total, resolved.record, resolved.criteria,
                                        language)  # fmt: skip
        return Counted(resolved.record, dict(resolved.criteria), n, matched, total,
                       sentence), vectors  # fmt: skip

    return count


def build_service(settings: Settings) -> AskService:
    """The real pipeline: loads bge-m3, the reranker and the spaCy models of the PII masker
    (slow; once, at startup), turns tracing on when allowed (start_tracing) and the cache
    when CACHE_ENABLED and the corpus version are there (Redis may come up later)."""
    start_tracing(settings)
    retriever = Retriever(settings, rerank=True)
    cap = cap_from_settings(settings)
    llm = client_from_settings(run="api", cache=settings.api_llm_cache, daily_cap=cap)
    aliases = guard_aliases(settings.sources_file)
    guard = PiiGuard(PiiMasker(settings), aliases)

    def prepare(q: Question) -> tuple[Retrieval, Prepared]:
        return prepare_question(q, retriever, settings, search=q.search or None,
                                history=q.history, vectors=q.vectors)  # fmt: skip

    async def answer(p: Prepared) -> Answer:
        return await complete(p, llm, aliases, guard=guard.answer)

    async def rewrite(question: str, history: list[tuple[str, str]]) -> str:
        """The follow-up rewritten for retrieval; the question itself on any failure."""
        text, _ = await standalone(question, history, llm, model=settings.generator_model,
                                   providers=settings.generator_providers,
                                   temperature=settings.llm_temperature)  # fmt: skip
        return text

    def qdrant_ok() -> bool:
        retriever.client.get_collection(retriever.collection)
        return True

    async def close() -> None:
        guard.close()
        await llm.aclose()
        if cap is not None:
            await cap.aclose()

    return AskService(
        prepare,
        answer,
        guard.question,
        qdrant_ok,
        settings,
        close=close,
        cache=cache_from_settings(settings, aliases),
        mask_turns=guard.turns,
        rewrite=rewrite,
        count=build_counter(settings, retriever.encoder.encode_query),
    )
