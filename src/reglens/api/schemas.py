"""API contract (docs/api_contract.md): the request and the server-sent events.

POST /api/v1/ask answers with a stream of events, in this order: one or more `status`,
then `sources`, `answer` (one or more text chunks) and `done`; an `error` can replace the
rest at any point and ends the stream. Every model is strict and forbids unknown fields.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

STRICT = ConfigDict(strict=True, extra="forbid")

Stage = Literal["retrieve", "generate"]


class AskRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)

    question: str = Field(min_length=3, max_length=1000)
    language: Literal["en", "fr"]


class StatusEvent(BaseModel):
    """A pipeline stage has started: retrieve (question masking, cache lookup, search,
    rerank, source choice) or generate (the LLM call, the output PII guard and the
    grounding check)."""

    model_config = STRICT
    stage: Stage


class SourceItem(BaseModel):
    model_config = STRICT
    label: str  # "S1" ... "S5", as cited in the answer
    id: str  # parent unit, e.g. "dora#art-19", "incident_log#INC-0010"
    title: str  # e.g. "DORA, Art. 19", "POL-005 — 3. Reporting of major incidents"
    ref: str  # the act and article, or the record id: "DORA, Art. 19", "INC-0010"
    text: str  # the passage exactly as the generator read it (masked, like the corpus)
    excerpt: bool  # True when the passage is part of its unit, not the whole of it


class SourcesEvent(BaseModel):
    model_config = STRICT
    sources: list[SourceItem]


class AnswerEvent(BaseModel):
    """One chunk of the checked answer; the chunks joined give the whole answer."""

    model_config = STRICT
    text: str


class DoneEvent(BaseModel):
    model_config = STRICT
    # None: answered; "model": the generator refused; "guard": the grounding check
    # replaced an answer that stated something its sources do not contain
    refused_by: Literal["model", "guard"] | None
    # whether the answer passed the grounding check; None when the model refused (no check)
    grounded: bool | None
    # personal data masked in the answer by the output guard: spans per entity type
    # ({"PERSON": 1}); empty when nothing was masked
    pii_masked: dict[str, int]
    # "hit": the stored answer of the same question (same writing once normalized), sent
    # again without retrieval or the LLM; "miss": answered by the pipeline, then stored;
    # "off": no cache for this question (turned off, Redis unreachable, or personal data
    # masked in the question)
    cache: Literal["hit", "miss", "off"]
    latency_ms: dict[str, float]  # per stage, and "total"


class ErrorEvent(BaseModel):
    model_config = STRICT
    message: str


class HealthResponse(BaseModel):
    """GET /api/v1/health: 200 when `qdrant` and `models` are true, otherwise 503."""

    model_config = STRICT
    qdrant: bool  # the collection answers
    models: bool  # bge-m3 and the reranker are loaded
    cache: bool  # information only (never a 503): Redis answers and the cache is on


Event = StatusEvent | SourcesEvent | AnswerEvent | DoneEvent | ErrorEvent

EVENT_NAMES: dict[type[BaseModel], str] = {
    StatusEvent: "status", SourcesEvent: "sources", AnswerEvent: "answer",
    DoneEvent: "done", ErrorEvent: "error",
}  # fmt: skip


def sse(event: Event) -> str:
    """One server-sent event: `event: <name>`, `data: <json>`, then a blank line."""
    return f"event: {EVENT_NAMES[type(event)]}\ndata: {event.model_dump_json()}\n\n"
