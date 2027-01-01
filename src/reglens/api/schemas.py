"""API contract (docs/api_contract.md): the request and the server-sent events.

POST /api/v1/ask answers with a stream of events, in this order: one or more `status`,
then `sources`, `answer` (one or more text chunks) and `done`; an `error` can replace the
rest at any point and ends the stream. Every model is strict and forbids unknown fields.

A request may carry `history`, the finished turns of the conversation so far, so a
follow-up that omits its subject can be answered (docs/design_conversation_history.md).
It defaults to empty, so a client that knows nothing about it keeps working unchanged.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

STRICT = ConfigDict(strict=True, extra="forbid")

Stage = Literal["retrieve", "generate"]

# Prior turns accepted in one request. Over this is a 422, never a silent truncation: a
# client that sends more has a bug, and dropping the oldest turns quietly would answer a
# different question from the one it asked. Fewer turns than this reach the generator
# (decision C3); this cap is only what the API will take in.
MAX_HISTORY_TURNS = 4


class Turn(BaseModel):
    """One finished exchange, sent back by the client as context for a follow-up.

    The API stores no thread (decision C1): the client holds the conversation and sends it,
    which keeps the API stateless and Redis optional. Everything here is therefore
    untrusted — nothing stops a caller sending text this API never produced — so both
    fields go through the PII guard again on every request (decision C4).
    """

    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)

    question: str = Field(min_length=3, max_length=1000)
    answer: str = Field(min_length=1, max_length=4000)


class AskRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)

    question: str = Field(min_length=3, max_length=1000)
    language: Literal["en", "fr"]
    # Oldest turn first; the turn being asked is `question`, never the last entry here.
    history: list[Turn] = Field(default_factory=list, max_length=MAX_HISTORY_TURNS)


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


class AggregationEvent(BaseModel):
    """A counting question, answered from the records instead of from passages.

    Sent once, before the answer, and only on that route. An exact count cannot be evidenced
    the way a quoted passage is: 47 matching incidents do not fit in five source slots, and
    sending five of them would imply the answer rests on those five. So the evidence here is
    the query - the criteria it resolved to, every matching id, and how many rows it ran over
    - and `sources` is sent empty rather than filled with passages the count does not use.
    """

    model_config = STRICT
    record: Literal["incident", "provider", "policy"]
    count: int  # the answer
    # The parameters the question resolved to, as field -> value. What the reader has to be
    # able to check: a surprising count is usually a different question than they meant.
    criteria: dict[str, str | bool]
    matched: list[str]  # the ids of every matching record, not a sample
    total_rows: int  # how many rows the query ran over, so the count reads as "47 of 200"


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
    # Which path answered: "retrieval" is the pipeline as it has always been, "aggregation" a
    # count over the records. null when no router is loaded, so an older client reads nothing
    # it did not expect.
    route: Literal["retrieval", "aggregation"] | None = None


class ErrorEvent(BaseModel):
    model_config = STRICT
    message: str


class HealthResponse(BaseModel):
    """GET /api/v1/health: 200 when `qdrant` and `models` are true, otherwise 503."""

    model_config = STRICT
    qdrant: bool  # the collection answers
    models: bool  # bge-m3 and the reranker are loaded
    cache: bool  # information only (never a 503): Redis answers and the cache is on


Event = StatusEvent | SourcesEvent | AggregationEvent | AnswerEvent | DoneEvent | ErrorEvent

EVENT_NAMES: dict[type[BaseModel], str] = {
    StatusEvent: "status", SourcesEvent: "sources", AggregationEvent: "aggregation",
    AnswerEvent: "answer", DoneEvent: "done", ErrorEvent: "error",
}  # fmt: skip


def sse(event: Event) -> str:
    """One server-sent event: `event: <name>`, `data: <json>`, then a blank line."""
    return f"event: {EVENT_NAMES[type(event)]}\ndata: {event.model_dump_json()}\n\n"
