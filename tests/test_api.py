"""API: request validation, event order and format, refusals and errors (pipeline faked:
no model, no Qdrant, no LLM call)."""

import asyncio
import json
import logging
from typing import Any

import pytest
from fastapi.testclient import TestClient

from reglens.api.app import create_app
from reglens.api.schemas import AskRequest
from reglens.api.service import AskService, answer_chunks, source_ref
from reglens.config import Settings
from reglens.generation.answer import REFUSAL, Answer, Prepared, Source
from reglens.generation.openrouter import LLMError
from reglens.retrieval.retriever import Retrieval

QUESTION = {"question": "When must a major ICT incident be notified?", "language": "en"}
SOURCES = [
    Source("S1", "dora", "dora#art-19", "en", "DORA, Art. 19 (excerpt)", "text"),
    Source("S2", "incident_log", "incident_log#INC-0010", "en", "Incident log — INC-0010", "t"),
    Source("S3", "POL-005", "POL-005#s3", "en", "POL-005 — 3. Reporting", "text"),
]
TEXT = " ".join(f"word{i}" for i in range(45)) + " [S1]."


def settings(**kw: Any) -> Settings:
    return Settings(api_answer_chunk_words=20, **kw)


def fake_prepare(req: AskRequest) -> tuple[Retrieval, Prepared]:
    return Retrieval(hits=[], ms={"rerank": 10.0}), Prepared(req.language, SOURCES, {}, {})


def answering(text: str = TEXT, refused_by: str | None = None) -> Any:
    async def complete(p: Prepared) -> Answer:
        return Answer(text, refused_by is not None, p.sources, refused_by=refused_by)

    return complete


def service(prepare: Any = fake_prepare, complete: Any = None, qdrant_ok: Any = None,
            **kw: Any) -> AskService:  # fmt: skip
    return AskService(prepare, complete or answering(), qdrant_ok or (lambda: True),
                      settings(**kw))  # fmt: skip


def events(svc: AskService, body: dict[str, Any] = QUESTION) -> list[tuple[str, Any]]:
    """(event name, data) of the stream, checking the SSE framing of every event."""
    with TestClient(create_app(svc)) as client:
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
])  # fmt: skip
def test_a_bad_request_gets_422_and_no_stream(body: dict[str, Any]) -> None:
    calls: list[AskRequest] = []

    def prepare(req: AskRequest) -> tuple[Retrieval, Prepared]:
        calls.append(req)
        return fake_prepare(req)

    with TestClient(create_app(service(prepare))) as client:
        assert client.post("/api/v1/ask", json=body).status_code == 422
    assert calls == []


def test_question_length_limits_are_accepted() -> None:
    assert AskRequest(question="abc", language="fr").question == "abc"
    assert len(AskRequest(question="x" * 1000, language="en").question) == 1000


# ---------- event order and format ----------


def test_an_answer_streams_status_sources_answer_chunks_then_done() -> None:
    out = events(service())
    names = [n for n, _ in out]
    assert names == ["status", "status", "sources", "answer", "answer", "answer", "done"]
    assert [d["stage"] for n, d in out if n == "status"] == ["retrieve", "generate"]
    assert "".join(d["text"] for n, d in out if n == "answer") == TEXT
    sources = out[2][1]["sources"]
    assert sources[0] == {"label": "S1", "id": "dora#art-19", "title": "DORA, Art. 19 (excerpt)",
                          "ref": "DORA, Art. 19"}  # fmt: skip
    assert [s["ref"] for s in sources[1:]] == ["INC-0010", "POL-005, section 3"]
    done = out[-1][1]
    assert done["refused_by"] is None and done["grounded"] is True
    assert done["latency_ms"]["rerank"] == 10.0 and done["latency_ms"]["total"] > 0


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


# ---------- errors ----------


def test_a_retrieval_failure_becomes_an_error_event_without_details(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def prepare(req: AskRequest) -> tuple[Retrieval, Prepared]:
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
    assert resp.status_code == 200 and resp.json() == {"qdrant": True, "models": True}


def test_health_is_503_when_qdrant_does_not_answer() -> None:
    def down() -> bool:
        raise ConnectionError("refused")

    with TestClient(create_app(service(qdrant_ok=down))) as client:
        resp = client.get("/api/v1/health")
    assert resp.status_code == 503 and resp.json() == {"qdrant": False, "models": True}
