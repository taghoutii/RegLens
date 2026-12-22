"""One question through the pipeline, as API events (verify, then stream).

The pipeline runs unchanged (reglens/generation/pipeline.py, then answer.complete with
the grounding check). The CPU-heavy part (embedding, search, reranking, source choice)
runs in a one-worker thread pool, so it never blocks the event loop and questions queue
for the CPU instead of competing for it; the LLM call is already asynchronous. Nothing is
streamed before the answer has passed the grounding check: then the sources, the checked
answer in chunks and `done`. A refusal (from the model or the check) follows the same
path. A timeout or any error becomes one `error` event; the logs name the error type only,
never the question (it may contain personal data). A timed-out thread cannot be stopped:
it finishes in the background, and the next question waits for it.
"""

import asyncio
import logging
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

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
from reglens.generation.answer import EXCERPT, Answer, Prepared, Source, complete
from reglens.generation.openrouter import BudgetExceededError, LLMError, client_from_settings
from reglens.generation.pipeline import guard_aliases, prepare_question
from reglens.retrieval.retriever import Retrieval, Retriever

logger = logging.getLogger("reglens.api")

PrepareFn = Callable[[AskRequest], tuple[Retrieval, Prepared]]
CompleteFn = Callable[[Prepared], Awaitable[Answer]]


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
    def __init__(self, prepare: PrepareFn, complete: CompleteFn, qdrant_ok: Callable[[], bool],
                 settings: Settings,
                 close: Callable[[], Awaitable[None]] | None = None) -> None:  # fmt: skip
        self.prepare = prepare
        self.complete = complete
        self.qdrant_ok = qdrant_ok
        self.timeout = settings.api_timeout_seconds
        self.chunk_words = settings.api_answer_chunk_words
        self.health_timeout = settings.api_health_timeout_seconds
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pipeline")
        self._close = close

    async def ask(self, req: AskRequest) -> AsyncIterator[Event]:
        """status (retrieve) -> status (generate) -> sources -> answer chunks -> done, or
        an error event at any point (then the stream ends)."""
        loop = asyncio.get_running_loop()
        t0 = time.perf_counter()
        deadline = loop.time() + self.timeout
        stage: Stage = "retrieve"
        try:
            yield StatusEvent(stage=stage)
            work = loop.run_in_executor(self.executor, self.prepare, req)
            found, prepared = await asyncio.wait_for(work, deadline - loop.time())
            stage = "generate"
            yield StatusEvent(stage=stage)
            t = time.perf_counter()
            result = await asyncio.wait_for(self.complete(prepared),
                                            max(deadline - loop.time(), 0))  # fmt: skip
            generate_ms = round((time.perf_counter() - t) * 1000, 1)
        except Exception as e:
            logger.error("question failed during %s: %s", stage, type(e).__name__)
            yield ErrorEvent(message=error_message(e, self.timeout))
            return
        yield SourcesEvent(sources=[SourceItem(label=s.label, id=s.parent_id, title=s.title,
                                               ref=source_ref(s))
                                    for s in result.sources])  # fmt: skip
        for chunk in answer_chunks(result.text, self.chunk_words):
            yield AnswerEvent(text=chunk)
        latency = {**found.ms, **prepared.ms, "generate": generate_ms,
                   "total": round((time.perf_counter() - t0) * 1000, 1)}  # fmt: skip
        refused_by: Literal["model", "guard"] | None = None
        if result.refused_by in ("model", "guard"):
            refused_by = "model" if result.refused_by == "model" else "guard"
        # the grounding check runs only on an answer, not on a model refusal
        grounded = None if refused_by == "model" else refused_by is None
        yield DoneEvent(refused_by=refused_by, grounded=grounded, latency_ms=latency)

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


def build_service(settings: Settings) -> AskService:
    """The real pipeline: loads bge-m3 and the reranker (slow; once, at startup)."""
    retriever = Retriever(settings, rerank=True)
    llm = client_from_settings(run="api")
    aliases = guard_aliases(settings.sources_file)

    def prepare(req: AskRequest) -> tuple[Retrieval, Prepared]:
        return prepare_question(req, retriever, settings)

    async def answer(p: Prepared) -> Answer:
        return await complete(p, llm, aliases)

    def qdrant_ok() -> bool:
        retriever.client.get_collection(retriever.collection)
        return True

    return AskService(prepare, answer, qdrant_ok, settings, close=llm.aclose)
