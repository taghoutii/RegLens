"""API: request validation, event order and format, refusals and errors, question masking,
the output guard in `done`, tracing and the answer cache (pipeline, masker, Redis and
Langfuse faked: no model, no Qdrant, no Redis, no LLM call, no network)."""

import asyncio
import json
import logging
import threading
import time
from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock

import langfuse
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from reglens import aggregation
from reglens.api.app import create_app
from reglens.api.cache import ExactCache, ExactKey
from reglens.api.schemas import MAX_HISTORY_TURNS, AskRequest, Turn
from reglens.api.service import (
    AskService,
    Counted,
    PrepareFn,
    Question,
    answer_chunks,
    build_service,
    source_ref,
    start_tracing,
)
from reglens.config import Settings
from reglens.generation.answer import REFUSAL, Answer, Prepared, Source
from reglens.generation.openrouter import LLMError
from reglens.generation.pipeline import Asked
from reglens.observability import tracing
from reglens.retrieval.retriever import Retrieval
from tests.tracing_stubs import BrokenLangfuse, FakeLangfuse

QUESTION = {"question": "When must a major ICT incident be notified?", "language": "en"}
SOURCES = [
    Source("S1", "dora", "dora#art-19", "en", "DORA, Art. 19 (excerpt)", "text"),
    Source("S2", "incident_log", "incident_log#INC-0010", "en", "Incident log — INC-0010", "t"),
    Source("S3", "POL-005", "POL-005#s3", "en", "POL-005 — 3. Reporting", "text"),
]
TEXT = " ".join(f"word{i}" for i in range(45)) + " [S1]."


@pytest.fixture(autouse=True)
def tracing_off(monkeypatch: Any) -> Iterator[None]:
    tracing.reset()
    # trace-level attributes: a stand-in, so no test touches the real OpenTelemetry context
    monkeypatch.setattr(langfuse, "propagate_attributes", lambda **_: MagicMock())
    yield
    tracing.reset()


def settings(**kw: Any) -> Settings:
    return Settings(_env_file=None, api_answer_chunk_words=20, **kw)


def fake_prepare(q: Asked) -> tuple[Retrieval, Prepared]:
    return Retrieval(hits=[], ms={"rerank": 10.0}), Prepared(q.language, SOURCES, {}, {})


def answering(text: str = TEXT, refused_by: str | None = None,
              pii: dict[str, int] | None = None) -> Any:  # fmt: skip
    async def complete(p: Prepared) -> Answer:
        return Answer(text, refused_by is not None, p.sources, refused_by=refused_by,
                      pii_masked=pii or {})  # fmt: skip

    return complete


async def mask_alice(text: str, language: str) -> tuple[str, dict[str, int]]:
    """A stand-in masker that masks the name Alice Martin."""
    if "Alice Martin" not in text:
        return text, {}
    return text.replace("Alice Martin", "<PERSON>"), {"PERSON": 1}


MaskedTurnsT = tuple[list[tuple[str, str]], dict[str, int]]


async def mask_turns_alice(pairs: list[tuple[str, str]], language: str) -> MaskedTurnsT:
    """The history counterpart of `mask_alice`."""
    out, masked = [], 0
    for question, answer in pairs:
        q, cq = await mask_alice(question, language)
        a, ca = await mask_alice(answer, language)
        masked += sum(cq.values()) + sum(ca.values())
        out.append((q, a))
    return out, ({"PERSON": masked} if masked else {})


async def rewrite_marker(question: str, history: list[tuple[str, str]]) -> str:
    """A stand-in rewriter: recognisable, and it never repeats the question."""
    return f"standalone({question})"


def service(prepare: Any = fake_prepare, complete: Any = None, qdrant_ok: Any = None,
            mask: Any = mask_alice, cache: Any = None, mask_turns: Any = mask_turns_alice,
            rewrite: Any = rewrite_marker, count: Any = None,
            **kw: Any) -> AskService:  # fmt: skip
    return AskService(prepare, complete or answering(), mask, qdrant_ok or (lambda: True),
                      settings(**kw), cache=cache, mask_turns=mask_turns, rewrite=rewrite,
                      count=count)  # fmt: skip


def events(svc: AskService, body: dict[str, Any] = QUESTION) -> list[tuple[str, Any]]:
    """(event name, data) of the stream, checking the SSE framing of every event."""
    with TestClient(create_app(svc)) as client:
        return stream(client, body)


def stream(client: TestClient, body: dict[str, Any] = QUESTION) -> list[tuple[str, Any]]:
    resp = client.post("/api/v1/ask", json=body)
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    out = []
    for block in resp.text.split("\n\n")[:-1]:
        name, data = block.split("\n")
        assert name.startswith("event: ") and data.startswith("data: ")
        out.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    assert resp.text.endswith("\n\n")
    return out


# ---------- request validation ----------


@pytest.mark.parametrize("body", [
    {"question": "", "language": "en"},
    {"question": "ab", "language": "en"},
    {"question": "      ", "language": "en"},  # blank once stripped
    {"question": "x" * 1001, "language": "en"},
    {"question": "When must an incident be notified?"},  # language required
    {"question": "When must an incident be notified?", "language": None},
    {"question": "When must an incident be notified?", "language": "de"},
    {"question": 12345, "language": "en"},  # strict: no number to text
    {**QUESTION, "top_k": 5},  # unknown field
    {**QUESTION, "history": [{"question": "What must be reported?", "answer": "A."}] * 5},
    {**QUESTION, "history": [{"question": "ab", "answer": "A."}]},        # turn too short
    {**QUESTION, "history": [{"question": "x" * 1001, "answer": "A."}]},  # turn too long
    {**QUESTION, "history": [{"question": "What must be reported?", "answer": ""}]},
    {**QUESTION, "history": [{"question": "What must be reported?", "answer": "x" * 4001}]},
    {**QUESTION, "history": [{"question": "What must be reported?"}]},    # answer required
    {**QUESTION, "history": [{"question": "What must be reported?", "answer": "A.",
                              "sources": []}]},                          # unknown field
    {**QUESTION, "history": [{"question": 1, "answer": "A."}]},           # strict
    {**QUESTION, "history": {"question": "What must be reported?", "answer": "A."}},
    {**QUESTION, "history": None},
])  # fmt: skip
def test_a_bad_request_gets_422_and_no_stream(body: dict[str, Any]) -> None:
    calls: list[Asked] = []

    def prepare(q: Asked) -> tuple[Retrieval, Prepared]:
        calls.append(q)
        return fake_prepare(q)

    with TestClient(create_app(service(prepare))) as client:
        assert client.post("/api/v1/ask", json=body).status_code == 422
    assert calls == []


def test_question_length_limits_are_accepted() -> None:
    assert AskRequest(question="abc", language="fr").question == "abc"
    assert len(AskRequest(question="x" * 1000, language="en").question) == 1000


# ---------- history (docs/design_conversation_history.md) ----------


def test_a_request_without_history_has_an_empty_one() -> None:
    """The field is additive: a client that knows nothing about it keeps working."""
    assert AskRequest(question="When must an incident be notified?", language="en").history == []


def test_history_up_to_the_cap_is_accepted() -> None:
    turns = [{"question": f"Question {i} about incidents?", "answer": f"Answer {i}."}
             for i in range(MAX_HISTORY_TURNS)]  # fmt: skip
    req = AskRequest(question="And the deadlines?", language="en", history=turns)  # type: ignore[arg-type]
    assert len(req.history) == MAX_HISTORY_TURNS
    assert req.history[0].question == "Question 0 about incidents?"
    assert req.history[0].answer == "Answer 0."


def test_a_history_turn_is_stripped_like_a_question() -> None:
    req = AskRequest(
        question="And the deadlines?",
        language="en",
        history=[Turn(question="  What must be reported?  ", answer="  Major incidents.  ")],
    )
    assert req.history[0].question == "What must be reported?"
    assert req.history[0].answer == "Major incidents."


def test_history_over_the_cap_is_rejected_rather_than_truncated() -> None:
    """Dropping the oldest turns quietly would answer a different question from the one
    the client asked, so the cap is a 422 and never a silent truncation."""
    turns = [{"question": f"Question {i} about incidents?", "answer": f"Answer {i}."}
             for i in range(MAX_HISTORY_TURNS + 1)]  # fmt: skip
    with pytest.raises(ValidationError):
        AskRequest(question="And the deadlines?", language="en", history=turns)  # type: ignore[arg-type]


HISTORY = [{"question": "What must be reported?", "answer": "Major ICT-related incidents."}]


def asking(body: dict[str, Any], **kw: Any) -> list[Question]:
    """The questions the pipeline received for one request."""
    calls: list[Question] = []

    def prepare(q: Question) -> tuple[Retrieval, Prepared]:
        calls.append(q)
        return fake_prepare(q)

    with TestClient(create_app(service(prepare, **kw))) as client:
        assert client.post("/api/v1/ask", json=body).status_code == 200
    return calls


def test_a_question_without_history_retrieves_with_itself() -> None:
    """No history, nothing rewritten: exactly the behaviour before conversations."""
    [q] = asking(QUESTION)
    assert (q.question, q.search, q.history) == (QUESTION["question"], "", ())


def test_a_follow_up_is_rewritten_for_retrieval_only() -> None:
    """The rewrite reaches `search`; `question` keeps the wording the person typed, and
    the earlier turns reach the prompt."""
    [q] = asking({**QUESTION, "history": HISTORY})
    assert q.question == QUESTION["question"]
    assert q.search == f"standalone({QUESTION['question']})"
    assert q.history == (("What must be reported?", "Major ICT-related incidents."),)


def test_a_rewrite_that_changes_nothing_leaves_the_search_text_empty() -> None:
    """A question that already stands on its own is retrieved with itself, not with a
    copy: `search` empty means "the question", so nothing downstream has to compare."""

    async def unchanged(question: str, history: list[tuple[str, str]]) -> str:
        return question

    [q] = asking({**QUESTION, "history": HISTORY}, rewrite=unchanged)
    assert q.search == ""


def test_the_history_is_masked_before_the_rewrite_and_the_prompt_see_it() -> None:
    history = [{"question": "Who owns INC-0010?", "answer": "Alice Martin owns it."}]
    [q] = asking({**QUESTION, "history": history})
    assert q.history == (("Who owns INC-0010?", "<PERSON> owns it."),)
    assert "Alice Martin" not in str(q.history)


def test_a_question_with_history_is_neither_looked_up_nor_stored() -> None:
    """CONV-06. The cache key is built from the question alone, so "and the deadlines?"
    would match that wording in any other conversation."""
    cache, redis = exact_cache()
    out = events(service(cache=cache), {**QUESTION, "history": HISTORY})
    done = dict(out[-1][1])
    assert done["cache"] == "off"
    assert redis.data == {}  # nothing written
    # and the same question without history still uses the cache
    out = events(service(cache=cache), QUESTION)
    assert dict(out[-1][1])["cache"] == "miss"
    assert redis.data != {}


# ---------- event order and format ----------


def test_an_answer_streams_status_sources_answer_chunks_then_done() -> None:
    out = events(service())
    names = [n for n, _ in out]
    assert names == ["status", "status", "sources", "answer", "answer", "answer", "done"]
    assert [d["stage"] for n, d in out if n == "status"] == ["retrieve", "generate"]
    assert "".join(d["text"] for n, d in out if n == "answer") == TEXT
    sources = out[2][1]["sources"]
    assert sources[0] == {"label": "S1", "id": "dora#art-19", "title": "DORA, Art. 19 (excerpt)",
                          "ref": "DORA, Art. 19", "text": "text", "excerpt": True}  # fmt: skip
    assert [s["excerpt"] for s in sources] == [True, False, False]
    assert [s["ref"] for s in sources[1:]] == ["INC-0010", "POL-005, section 3"]
    done = out[-1][1]
    assert done["refused_by"] is None and done["grounded"] is True and done["pii_masked"] == {}
    assert done["latency_ms"]["rerank"] == 10.0 and done["latency_ms"]["total"] > 0
    assert {"mask", "generate"} <= set(done["latency_ms"])


def test_a_model_refusal_comes_through_the_same_stream() -> None:
    out = events(service(complete=answering(REFUSAL["en"], "model")))
    assert [n for n, _ in out] == ["status", "status", "sources", "answer", "done"]
    assert out[3][1]["text"] == REFUSAL["en"]
    assert out[-1][1]["refused_by"] == "model" and out[-1][1]["grounded"] is None


def test_an_answer_replaced_by_the_grounding_check_is_refused_by_the_guard() -> None:
    out = events(service(complete=answering(REFUSAL["fr"], "guard")),
                 {"question": "Quel délai pour notifier ?", "language": "fr"})  # fmt: skip
    assert out[3][1]["text"] == REFUSAL["fr"]
    assert out[-1][1]["refused_by"] == "guard" and out[-1][1]["grounded"] is False


def test_answer_chunks_give_the_text_back_exactly() -> None:
    for text in ["", "one", "  lead and  double  spaces\nnew line ", TEXT]:
        assert "".join(answer_chunks(text, 3)) == text
    assert len(answer_chunks(TEXT, 20)) == 3


def test_source_refs_name_the_article_or_the_record() -> None:
    assert [source_ref(s) for s in SOURCES] == ["DORA, Art. 19", "INC-0010", "POL-005, section 3"]
    assert source_ref(Source("S1", "register", "register#PRV-003", "en", "t", "x")) == "PRV-003"


# ---------- browser access (CORS) ----------


def test_only_the_allowed_origins_may_call_the_api_from_a_browser() -> None:
    app = create_app(service(), allowed_origins=["http://ui.test"])
    preflight = {"Access-Control-Request-Method": "POST",
                 "Access-Control-Request-Headers": "content-type"}  # fmt: skip
    with TestClient(app) as client:
        ok = client.options("/api/v1/ask", headers={"Origin": "http://ui.test", **preflight})
        other = client.options("/api/v1/ask", headers={"Origin": "http://evil.test", **preflight})
        answer = client.post("/api/v1/ask", json=QUESTION, headers={"Origin": "http://ui.test"})
    assert ok.status_code == 200
    assert ok.headers["access-control-allow-origin"] == "http://ui.test"
    assert other.status_code == 400 and "access-control-allow-origin" not in other.headers
    assert answer.headers["access-control-allow-origin"] == "http://ui.test"


# ---------- errors ----------


def test_a_retrieval_failure_becomes_an_error_event_without_details(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def prepare(q: Asked) -> tuple[Retrieval, Prepared]:
        raise RuntimeError("secret detail")

    with caplog.at_level(logging.ERROR, logger="reglens.api"):
        out = events(service(prepare))
    assert out == [("status", {"stage": "retrieve"}), ("error", {"message": "Internal error."})]
    assert "RuntimeError" in caplog.text  # the type is logged...
    assert QUESTION["question"] not in caplog.text and "secret" not in caplog.text  # not these


def test_an_llm_failure_becomes_an_error_event_after_the_generate_status() -> None:
    async def complete(p: Prepared) -> Answer:
        raise LLMError("HTTP 503")

    out = events(service(complete=complete))
    assert [n for n, _ in out] == ["status", "status", "error"]
    assert out[-1][1] == {"message": "The language model could not be reached."}


def test_a_timeout_becomes_an_error_event() -> None:
    async def complete(p: Prepared) -> Answer:
        await asyncio.sleep(5)
        raise AssertionError("not reached")

    out = events(service(complete=complete, api_timeout_seconds=0.2))
    assert [n for n, _ in out] == ["status", "status", "error"]
    assert out[-1][1]["message"].startswith("No answer within 0.2 s")


# ---------- health ----------


def test_health_is_200_when_qdrant_answers() -> None:
    with TestClient(create_app(service())) as client:
        resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    assert resp.json() == {"qdrant": True, "models": True, "cache": False}


def test_health_is_503_when_qdrant_does_not_answer() -> None:
    def down() -> bool:
        raise ConnectionError("refused")

    with TestClient(create_app(service(qdrant_ok=down))) as client:
        resp = client.get("/api/v1/health")
    assert resp.status_code == 503
    assert resp.json() == {"qdrant": False, "models": True, "cache": False}


# ---------- question masking and the output guard ----------

PERSONAL = {"question": "Did Alice Martin report INC-0072 on time?", "language": "en"}


def test_the_question_is_masked_before_retrieval_and_never_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    seen: list[Asked] = []

    def prepare(q: Asked) -> tuple[Retrieval, Prepared]:
        seen.append(q)
        logging.getLogger("reglens.retrieval").info("searching %s", q.question)
        return fake_prepare(q)

    with caplog.at_level(logging.DEBUG):
        out = events(service(prepare), PERSONAL)
    assert [(q.question, q.language) for q in seen] == \
        [("Did <PERSON> report INC-0072 on time?", "en")]  # fmt: skip
    assert out[-1][0] == "done" and "Alice" not in caplog.text


def test_a_masking_failure_becomes_an_error_event_and_nothing_is_retrieved() -> None:
    calls: list[Asked] = []

    async def mask(text: str, language: str) -> tuple[str, dict[str, int]]:
        raise RuntimeError("model not loaded")

    def prepare(q: Asked) -> tuple[Retrieval, Prepared]:
        calls.append(q)
        return fake_prepare(q)

    out = events(service(prepare, mask=mask), PERSONAL)
    assert out == [("status", {"stage": "retrieve"}), ("error", {"message": "Internal error."})]
    assert calls == []


def test_done_reports_what_the_output_guard_masked() -> None:
    out = events(service(complete=answering("Ask <PERSON> [S1].", pii={"PERSON": 1})))
    assert out[3][1]["text"] == "Ask <PERSON> [S1]."
    assert out[-1][1]["pii_masked"] == {"PERSON": 1} and out[-1][1]["refused_by"] is None


# ---------- tracing ----------


def traced_prepare(q: Asked) -> tuple[Retrieval, Prepared]:
    """A prepare step that records a span, as the retriever does, in the pipeline thread."""
    with tracing.span("pin"):
        return fake_prepare(q)


def test_a_question_is_traced_masked_with_the_pipeline_spans() -> None:
    fake = FakeLangfuse()
    tracing.init(settings(), client=fake)
    out = events(service(traced_prepare), PERSONAL)
    assert out[-1][0] == "done"
    assert fake.names()[:3] == ["question", "mask_question", "pin"]  # thread span joined
    root = fake.observations[0]
    assert root["metadata"]["run"] == "api"
    inputs = [u["input"] for u in root["updates"] if "input" in u]
    assert inputs == ["Did <PERSON> report INC-0072 on time?"]
    assert "Alice" not in repr(fake.observations)
    assert fake.flushed == 1  # at shutdown


def test_a_failing_tracing_backend_never_changes_the_events() -> None:
    def without_latency(out: list[tuple[str, Any]]) -> list[tuple[str, Any]]:
        return [(n, {k: v for k, v in d.items() if k != "latency_ms"}) for n, d in out]

    off = without_latency(events(service(traced_prepare), PERSONAL))
    tracing.init(settings(), client=BrokenLangfuse())
    assert without_latency(events(service(traced_prepare), PERSONAL)) == off


def test_api_tracing_false_keeps_tracing_off_even_with_keys(monkeypatch: Any) -> None:
    built: list[Any] = []

    def build(**kw: Any) -> FakeLangfuse:
        built.append(kw)
        return FakeLangfuse()

    monkeypatch.setattr(langfuse, "Langfuse", build)
    keys = {"langfuse_public_key": "pk-x", "langfuse_secret_key": "sk-x"}
    assert start_tracing(settings(api_tracing=False, **keys)) is False
    assert built == [] and not tracing.enabled()
    assert start_tracing(settings(**keys)) is True and len(built) == 1


def test_a_slow_flush_never_holds_the_shutdown() -> None:
    class SlowFlush(FakeLangfuse):
        def flush(self) -> None:
            time.sleep(3)

    tracing.init(settings(), client=SlowFlush())
    svc = service(api_tracing_flush_seconds=0.1)
    t0 = time.perf_counter()
    asyncio.run(svc.aclose())
    assert time.perf_counter() - t0 < 1.5


# ---------- answer cache (exact match) ----------


class FakeRedis:
    """GET / SET in a dict; `down` fails every call, as with Redis stopped."""

    def __init__(self, down: bool = False) -> None:
        self.down = down
        self.data: dict[str, bytes] = {}

    async def get(self, name: str) -> bytes | None:
        if self.down:
            raise ConnectionError("refused")
        return self.data.get(name)

    async def set(self, name: str, value: str, ex: int) -> bool:
        if self.down:
            raise ConnectionError("refused")
        self.data[name] = value.encode()
        return True

    async def ping(self) -> bool:
        if self.down:
            raise ConnectionError("refused")
        return True

    async def aclose(self) -> None:
        pass


def exact_cache(down: bool = False) -> tuple[ExactCache, FakeRedis]:
    redis = FakeRedis(down)
    return ExactCache(redis, settings(), ExactKey({"DORA": "dora"}, "v1")), redis


def counting(prepare: PrepareFn = fake_prepare) -> tuple[PrepareFn, list[Any]]:
    calls: list[Any] = []

    def wrapped(q: Any) -> tuple[Retrieval, Prepared]:
        calls.append(q)
        return prepare(q)

    return wrapped, calls


def without_latency(out: list[tuple[str, Any]]) -> list[tuple[str, Any]]:
    return [(n, {k: v for k, v in d.items() if k not in ("latency_ms", "cache")})
            for n, d in out]  # fmt: skip


def ask(client: TestClient, question: str, language: str = "en") -> list[tuple[str, Any]]:
    return stream(client, {"question": question, "language": language})


def test_a_miss_runs_the_pipeline_and_stores_the_answer() -> None:
    cache, redis = exact_cache()
    prepare, calls = counting()
    out = events(service(prepare, cache=cache))
    assert [n for n, _ in out] == ["status", "status", "sources", "answer", "answer", "answer",
                                   "done"]  # fmt: skip
    done = out[-1][1]
    assert done["cache"] == "miss" and len(calls) == 1
    assert {"mask", "cache_lookup", "rerank", "generate", "cache_store"} <= set(done["latency_ms"])
    assert len(redis.data) == 1
    stored = json.loads(next(iter(redis.data.values())))
    assert stored["question"] == QUESTION["question"]
    assert (
        stored["answer"]["text"] == TEXT
        and stored["answer"]["sources"][0]["ref"] == "DORA, Art. 19"
        and stored["answer"]["sources"][0]["text"] == "text"
    )


def test_the_same_question_hits_without_retrieval_or_the_llm() -> None:
    cache, _ = exact_cache()
    prepare, calls = counting()
    llm_calls: list[Prepared] = []

    async def complete(p: Prepared) -> Answer:
        llm_calls.append(p)
        result: Answer = await answering()(p)
        return result

    with TestClient(create_app(service(prepare, complete=complete, cache=cache))) as client:
        first = stream(client)
        second = stream(client)
    assert len(calls) == 1 and len(llm_calls) == 1  # the second question used neither
    assert [n for n, _ in second] == ["status", "sources", "answer", "answer", "answer", "done"]
    assert second[0][1] == {"stage": "retrieve"}  # no "generate" stage on a hit
    assert second[-1][1]["cache"] == "hit"
    assert set(second[-1][1]["latency_ms"]) == {"mask", "cache_lookup", "total"}
    assert without_latency(second) == [e for e in without_latency(first)
                                       if e != ("status", {"stage": "generate"})]  # fmt: skip


@pytest.mark.parametrize("again", [
    "When must a major ICT incident be notified under DORA article 19?",  # Art. -> article
    "when must a MAJOR ict incident be notified under dora art 19",  # case, no punctuation
    "  When must a major ICT incident   be notified under DORA Art. 19 ?",  # spacing
])  # fmt: skip
def test_normalized_writing_differences_hit(again: str) -> None:
    cache, _ = exact_cache()
    prepare, calls = counting()
    with TestClient(create_app(service(prepare, cache=cache))) as client:
        ask(client, "When must a major ICT incident be notified under DORA Art. 19?")
        out = ask(client, again)
    assert out[-1][1]["cache"] == "hit" and len(calls) == 1


@pytest.mark.parametrize("other", [
    "Under DORA Art. 19, by when must a major ICT incident be notified?",  # reworded
    "When must a major ICT incident be notified under DORA Art. 20?",  # another article
])  # fmt: skip
def test_a_reworded_or_other_question_misses(other: str) -> None:
    cache, _ = exact_cache()
    prepare, calls = counting()
    with TestClient(create_app(service(prepare, cache=cache))) as client:
        ask(client, "When must a major ICT incident be notified under DORA Art. 19?")
        out = ask(client, other)
    assert out[-1][1]["cache"] == "miss" and len(calls) == 2


def test_the_dpia_fria_swap_misses() -> None:
    dpia = (
        "Does the AI Act's fundamental rights impact assessment for our high-risk "
        "credit-scoring AI system replace the GDPR data protection impact assessment we "
        "already carry out, and what must that data protection impact assessment contain?"
    )
    fria = dpia.replace(
        "what must that data protection impact assessment contain",
        "what must the fundamental rights impact assessment contain",
    )
    cache, _ = exact_cache()
    prepare, calls = counting()
    with TestClient(create_app(service(prepare, cache=cache))) as client:
        ask(client, dpia)
        out = ask(client, fria)
    assert out[-1][1]["cache"] == "miss" and len(calls) == 2


def test_a_refusal_is_cached_and_sent_again_as_a_refusal() -> None:
    cache, _ = exact_cache()
    svc = service(complete=answering(REFUSAL["en"], "model"), cache=cache)
    with TestClient(create_app(svc)) as client:
        stream(client)
        out = stream(client)
    done = out[-1][1]
    assert done["cache"] == "hit" and done["refused_by"] == "model" and done["grounded"] is None
    assert out[2][1]["text"] == REFUSAL["en"]


def test_an_error_is_never_stored() -> None:
    cache, redis = exact_cache()

    async def complete(p: Prepared) -> Answer:
        raise LLMError("HTTP 503")

    out = events(service(complete=complete, cache=cache))
    assert out[-1][0] == "error" and redis.data == {}


def test_a_question_with_masked_personal_data_is_neither_looked_up_nor_stored() -> None:
    cache, redis = exact_cache()
    with TestClient(create_app(service(cache=cache))) as client:
        first = stream(client, PERSONAL)
        second = stream(client, PERSONAL)
    assert first[-1][1]["cache"] == second[-1][1]["cache"] == "off"
    assert "cache_lookup" not in second[-1][1]["latency_ms"] and redis.data == {}


def test_with_redis_down_the_question_is_answered_and_cache_is_off() -> None:
    cache, _ = exact_cache(down=True)
    out = events(service(cache=cache))
    assert [n for n, _ in out][-2:] == ["answer", "done"]
    assert out[-1][1]["cache"] == "off" and out[-1][1]["refused_by"] is None


def test_without_a_cache_cache_is_off() -> None:
    out = events(service())
    assert out[-1][1]["cache"] == "off" and "cache_lookup" not in out[-1][1]["latency_ms"]


def test_a_hit_does_not_wait_for_the_pipeline_worker() -> None:
    """A question being reranked holds the one pipeline worker; a cached question is
    answered meanwhile."""
    cache, _ = exact_cache()
    release = threading.Event()

    def prepare(q: Asked) -> tuple[Retrieval, Prepared]:
        if "slow" in q.question:
            release.wait(5)  # holds the worker until the hit is answered
        return fake_prepare(q)

    svc = service(prepare, cache=cache)
    with TestClient(create_app(svc)) as client:
        stream(client)  # stores QUESTION
        slow = threading.Thread(target=ask, args=(client, "A slow question about DORA?"))
        slow.start()
        time.sleep(0.2)  # the slow question now holds the worker
        t0 = time.perf_counter()
        out = stream(client)
        waited = time.perf_counter() - t0
        release.set()
        slow.join()
    assert out[-1][1]["cache"] == "hit" and waited < 2


def test_health_reports_the_cache_without_a_503() -> None:
    with TestClient(create_app(service(cache=exact_cache()[0]))) as client:
        assert client.get("/api/v1/health").json()["cache"] is True
    with TestClient(create_app(service(cache=exact_cache(down=True)[0]))) as client:
        resp = client.get("/api/v1/health")
    assert resp.status_code == 200 and resp.json()["cache"] is False


def test_a_hit_is_traced_with_the_lookup_and_the_cache_hit_score() -> None:
    fake = FakeLangfuse()
    tracing.init(settings(), client=fake)
    cache, _ = exact_cache()
    with TestClient(create_app(service(traced_prepare, cache=cache))) as client:
        stream(client)
        assert fake.scores["cache_hit"] == 0.0
        fake.observations.clear()
        stream(client)
    assert fake.scores["cache_hit"] == 1.0
    assert fake.names() == ["question", "mask_question", "cache_lookup"]  # no retrieval
    assert fake.observations[2]["updates"][0]["output"] == {"state": "hit"}
    root = fake.observations[0]["updates"]
    assert {"metadata": {"cache": "hit"}} in root and {"output": TEXT} in root


@pytest.mark.parametrize("on", [True, False])
def test_api_llm_cache_sets_the_llm_response_cache_of_the_api(monkeypatch: Any, on: bool) -> None:
    import reglens.api.service as service_module

    calls: list[dict[str, Any]] = []

    def client(**kw: Any) -> MagicMock:
        calls.append(kw)
        return MagicMock()

    for name in ("Retriever", "PiiMasker", "PiiGuard", "guard_aliases", "cache_from_settings",
                 "start_tracing", "cap_from_settings"):  # fmt: skip
        monkeypatch.setattr(service_module, name, MagicMock())
    monkeypatch.setattr(service_module, "client_from_settings", client)
    build_service(settings(api_llm_cache=on))
    assert len(calls) == 1
    assert calls[0]["run"] == "api" and calls[0]["cache"] is on


# ---------- the counting route (docs/api_contract.md, "The aggregation route") ----------

VECTORS = ([0.1, 0.2], {7: 0.5})


def counted(**kw: Any) -> Counted:
    fields: dict[str, Any] = {"record": "incident", "criteria": {"classification": "major"},
                              "count": 35, "matched": ["INC-0001", "INC-0004"],
                              "total_rows": 200, "text": "35 of 200 incidents match."}  # fmt: skip
    return Counted(**{**fields, **kw})


def counter(result: Counted | None) -> Any:
    """A router that has already decided, and hands back the vectors either way."""
    return lambda _text, _language: (result, VECTORS)


def test_a_counting_question_is_answered_from_the_records() -> None:
    names = [name for name, _ in events(service(count=counter(counted())))]
    assert names == ["status", "aggregation", "sources", "answer", "done"]


def test_the_aggregation_event_carries_the_query_not_passages() -> None:
    """The count, what it counted, every matching id, and what it counted out of."""
    found = dict(events(service(count=counter(counted()))))
    assert found["aggregation"] == {
        "record": "incident",
        "count": 35,
        "criteria": {"classification": "major"},
        "matched": ["INC-0001", "INC-0004"],
        "total_rows": 200,
    }
    assert found["sources"] == {"sources": []}  # the answer does not rest on passages
    assert found["answer"] == {"text": "35 of 200 incidents match."}


def test_a_counted_answer_states_the_route_and_skips_the_llm_stages() -> None:
    found = dict(events(service(count=counter(counted()))))
    done = found["done"]
    assert done["route"] == "aggregation"
    assert done["refused_by"] is None and done["grounded"] is True
    assert done["pii_masked"] == {} and done["cache"] == "off"
    # The generator never ran, so its stages are absent; routing is reported.
    assert "generate" not in done["latency_ms"] and "rerank" not in done["latency_ms"]
    assert "route" in done["latency_ms"]


def test_the_generate_status_is_never_sent_on_the_counting_route() -> None:
    stages = [data["stage"] for name, data in events(service(count=counter(counted())))
              if name == "status"]  # fmt: skip
    assert stages == ["retrieve"]


def test_a_question_the_router_declines_takes_the_retrieval_route() -> None:
    found = dict(events(service(count=counter(None))))
    assert found["done"]["route"] == "retrieval"
    assert found["sources"]["sources"] != []  # answered from passages, as before


def test_without_a_router_the_route_is_not_reported() -> None:
    """An older client reads nothing it did not expect."""
    assert dict(events(service()))["done"]["route"] is None


def test_the_question_is_embedded_once_for_both_routing_and_retrieval() -> None:
    """The vectors the router used are handed to the pipeline: the cost of routing every
    question is a dot product, not a second embedding."""
    prepare, calls = counting()
    events(service(prepare, count=counter(None)))
    assert [q.vectors for q in calls] == [VECTORS]


def test_a_counting_question_is_masked_like_any_other() -> None:
    """mask_alice replaces the name; the router sees the masked question, never the raw one."""
    seen: list[str] = []

    def spy(text: str, language: str) -> tuple[Counted | None, Any]:
        seen.append(text)
        return counted(), VECTORS

    question = "How many incidents did Alice Martin open?"
    events(service(count=spy), {**QUESTION, "question": question})
    assert seen == ["How many incidents did <PERSON> open?"]


def test_a_french_counting_question_is_answered_in_french() -> None:
    """The sentence is written from a template, so the language has to reach the template."""
    seen: list[str] = []

    def spy(text: str, language: str) -> tuple[Counted | None, Any]:
        seen.append(language)
        return counted(text=aggregation.sentence(35, 200, "incident", {}, language)), VECTORS

    found = dict(events(service(count=spy), {**QUESTION, "language": "fr"}))
    assert seen == ["fr"]
    assert found["answer"]["text"].startswith("35 incidents sur 200")
