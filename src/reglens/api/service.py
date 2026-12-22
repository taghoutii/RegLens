"""One question through the pipeline, as API events (verify, then stream).

The question is masked first (reglens/api/pii_guard.py): retrieval, the LLM, the trace
and the logs only ever see the masked question. The pipeline then runs unchanged
(reglens/generation/pipeline.py, then answer.complete with the output PII guard and the
grounding check). The CPU-heavy part (embedding, search, reranking, source choice) runs in
a one-worker thread pool, so it never blocks the event loop and questions queue for the
CPU instead of competing for it; the LLM call is already asynchronous. Nothing is
streamed before the answer has passed both checks: then the sources, the checked answer in
chunks and `done`. A refusal (from the model or the check) follows the same path. A
timeout or any error becomes one `error` event; the logs name the error type only, never
the question. A timed-out thread cannot be stopped: it finishes in the background, and the
next question waits for it.

Tracing (when on): one trace per question, with the same spans as the evaluation. The
work runs in its own task, so the trace never stays open across a `yield` of the stream;
the pipeline thread gets a copy of the task's context, so its spans join the trace.
Tracing calls never raise (reglens/observability/tracing.py) and send in the background.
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

from reglens.api.pii_guard import Masked, PiiGuard
from reglens.api.schemas import (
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
from reglens.config import Settings
from reglens.generation.answer import EXCERPT, PROMPT_HASH, Answer, Prepared, Source, complete
from reglens.generation.openrouter import BudgetExceededError, LLMError, client_from_settings
from reglens.generation.pipeline import Asked, guard_aliases, prepare_question
from reglens.ingestion.pii import PiiMasker
from reglens.observability import tracing
from reglens.retrieval.retriever import Retrieval, Retriever

logger = logging.getLogger("reglens.api")

PrepareFn = Callable[[Asked], tuple[Retrieval, Prepared]]
CompleteFn = Callable[[Prepared], Awaitable[Answer]]
MaskFn = Callable[[str, str], Awaitable[Masked]]  # (question, language) -> masked


@dataclass(frozen=True)
class Question:
    """The masked question, as the pipeline receives it."""

    question: str
    language: str


@dataclass
class Reply:
    found: Retrieval
    result: Answer
    mask_ms: float
    generate_ms: float  # the LLM call, the output PII guard and the grounding check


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
                 close: Callable[[], Awaitable[None]] | None = None) -> None:  # fmt: skip
        self.prepare = prepare
        self.complete = complete
        self.mask = mask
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
        result = reply.result
        yield SourcesEvent(sources=[SourceItem(label=s.label, id=s.parent_id, title=s.title,
                                               ref=source_ref(s))
                                    for s in result.sources])  # fmt: skip
        for chunk in answer_chunks(result.text, self.chunk_words):
            yield AnswerEvent(text=chunk)
        latency = {"mask": reply.mask_ms, **reply.found.ms, **result.ms,
                   "generate": reply.generate_ms,
                   "total": round((time.perf_counter() - t0) * 1000, 1)}  # fmt: skip
        refused_by: Literal["model", "guard"] | None = None
        if result.refused_by in ("model", "guard"):
            refused_by = "model" if result.refused_by == "model" else "guard"
        # the grounding check runs only on an answer, not on a model refusal
        grounded = None if refused_by == "model" else refused_by is None
        yield DoneEvent(refused_by=refused_by, grounded=grounded,
                        pii_masked=result.pii_masked, latency_ms=latency)  # fmt: skip

    async def answer(self, req: AskRequest, generating: asyncio.Event) -> Reply:
        """The work behind one question, in one trace when tracing is on: mask the
        question, prepare (pipeline thread), then generate; `generating` is set when the
        LLM stage starts."""
        loop = asyncio.get_running_loop()
        metadata = {"run": "api", "language": req.language, "prompt_hash": PROMPT_HASH}
        with tracing.trace("question", metadata=metadata) as root:
            t = time.perf_counter()
            with tracing.span("mask_question") as obs:
                text, counts = await self.mask(req.question, req.language)
                obs.update(output={"masked": counts})  # counts only, never the spans
            mask_ms = round((time.perf_counter() - t) * 1000, 1)
            root.update(input=text)  # the masked question only
            ctx = contextvars.copy_context()  # the open trace, for the pipeline's spans
            found, prepared = await loop.run_in_executor(
                self.executor, ctx.run, self.prepare, Question(text, req.language)
            )
            generating.set()
            t = time.perf_counter()
            result = await self.complete(prepared)
            generate_ms = round((time.perf_counter() - t) * 1000, 1)
            root.update(output=result.text)
        return Reply(found, result, mask_ms, generate_ms)

    async def qdrant_reachable(self) -> bool:
        """Checked in the default thread pool, not behind a running question."""
        try:
            return await asyncio.wait_for(asyncio.to_thread(self.qdrant_ok),
                                          self.health_timeout)  # fmt: skip
        except Exception as e:
            logger.warning("Qdrant check failed: %s", type(e).__name__)
            return False

    async def aclose(self) -> None:
        self.executor.shutdown(wait=False, cancel_futures=True)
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


def build_service(settings: Settings) -> AskService:
    """The real pipeline: loads bge-m3, the reranker and the spaCy models of the PII masker
    (slow; once, at startup), and turns tracing on when allowed (start_tracing)."""
    start_tracing(settings)
    retriever = Retriever(settings, rerank=True)
    llm = client_from_settings(run="api")
    aliases = guard_aliases(settings.sources_file)
    guard = PiiGuard(PiiMasker(settings), aliases)

    def prepare(q: Asked) -> tuple[Retrieval, Prepared]:
        return prepare_question(q, retriever, settings)

    async def answer(p: Prepared) -> Answer:
        return await complete(p, llm, aliases, guard=guard.answer)

    def qdrant_ok() -> bool:
        retriever.client.get_collection(retriever.collection)
        return True

    async def close() -> None:
        guard.close()
        await llm.aclose()

    return AskService(prepare, answer, guard.question, qdrant_ok, settings, close=close)
