"""Tracing is observability only: off without keys, and the same answer with it on."""

import asyncio
from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import langfuse
import pytest

from reglens.config import Settings
from reglens.generation import answer as ans
from reglens.generation.openrouter import Completion, LLMError
from reglens.observability import tracing
from reglens.retrieval.search import Hit
from tests.tracing_stubs import BrokenLangfuse, FakeLangfuse


@pytest.fixture(autouse=True)
def tracing_off(monkeypatch: Any) -> Iterator[None]:
    tracing.reset()
    # trace-level attributes: a stand-in, so no test touches the real OpenTelemetry context
    monkeypatch.setattr(langfuse, "propagate_attributes", lambda **_: MagicMock())
    yield
    tracing.reset()


def hit(parent: str) -> Hit:
    return Hit(f"{parent}/en", 0.9, {"parent_id": parent, "doc_id": parent.split("#")[0],
                                     "text": parent, "langue": "en",
                                     "type_doc": "regulations", "reglement": "DORA"})  # fmt: skip


def completion(text: str) -> Completion:
    return Completion(text=text, model="m", provider="mistral", input_tokens=100,
                      output_tokens=20, cost_usd=0.0, latency_seconds=0.5, attempts=0,
                      cached=True)  # fmt: skip


def run_answer(monkeypatch: Any, reply: str) -> ans.Answer:
    monkeypatch.setattr(ans, "parent_chunks", lambda client, coll, pid, lang: (None, [(0, pid)]))
    llm: Any = MagicMock()
    llm.chat = AsyncMock(return_value=completion(reply))
    return asyncio.run(ans.answer(
        "Is it reported?", "en", [hit("dora#art-19"), hit("dora#art-18")], llm=llm,
        model="m", providers=["mistral"], temperature=0.0, max_tokens=10, qdrant=MagicMock(),
        collection="c", budget=1500, count=len, aliases={},
    ))  # fmt: skip


def snapshot(a: ans.Answer) -> tuple[Any, ...]:
    return a.text, a.refused, a.refused_by, a.cited, a.ungrounded, [vars(s) for s in a.sources]


def test_without_keys_tracing_stays_off_and_no_client_is_built(monkeypatch: Any) -> None:
    built = MagicMock(side_effect=AssertionError("no Langfuse client without keys"))
    monkeypatch.setattr(langfuse, "Langfuse", built)
    keyless = Settings(_env_file=None, langfuse_public_key="", langfuse_secret_key="")
    assert tracing.init(keyless) is False and not tracing.enabled()
    run_answer(monkeypatch, "DORA requires it [S1].")
    tracing.flush()
    built.assert_not_called()


@pytest.mark.parametrize("reply", ["DORA requires it [S1].",  # answered, grounded
                                   "It must be reported within 72 hours [S1].",  # guard
                                   ans.REFUSAL["en"]])  # model refusal  # fmt: skip
def test_the_answer_and_its_sources_are_the_same_with_tracing_on(monkeypatch: Any,
                                                                reply: str) -> None:  # fmt: skip
    off = snapshot(run_answer(monkeypatch, reply))
    fake = FakeLangfuse()
    tracing.init(Settings(_env_file=None), client=fake)
    assert snapshot(run_answer(monkeypatch, reply)) == off
    assert fake.names()[:3] == ["answer", "choose_sources", "generator"]
    assert fake.scores["refused_by"] == {None: "none"}.get(off[2], off[2])


def test_a_trace_records_source_ids_and_titles_not_texts(monkeypatch: Any) -> None:
    fake = FakeLangfuse()
    tracing.init(Settings(_env_file=None), client=fake)
    run_answer(monkeypatch, "It must be reported within 72 hours [S1].")
    by_name = {o["name"]: o for o in fake.observations}
    chosen = by_name["choose_sources"]["updates"][0]["output"]
    assert chosen["sources"] == [{"id": "dora#art-19", "title": "DORA, Art. 19"},
                                 {"id": "dora#art-18", "title": "DORA, Art. 18"}]  # fmt: skip
    assert chosen["tokens_packed"] == len("dora#art-19") + len("dora#art-18")
    assert by_name["generator"]["input"] == {"sources": ["dora#art-19", "dora#art-18"]}
    assert by_name["generator"]["as_type"] == "generation"
    assert by_name["grounding_check"]["updates"][0]["output"]["ungrounded"]
    assert fake.scores == {"refused_by": "guard", "grounded": 0}


def test_a_failing_tracing_backend_never_raises_or_changes_the_answer(monkeypatch: Any) -> None:
    off = snapshot(run_answer(monkeypatch, "DORA requires it [S1]."))
    tracing.init(Settings(_env_file=None), client=BrokenLangfuse())
    assert snapshot(run_answer(monkeypatch, "DORA requires it [S1].")) == off


def test_an_error_of_the_traced_code_passes_through_unchanged(monkeypatch: Any) -> None:
    fake = FakeLangfuse()
    tracing.init(Settings(_env_file=None), client=fake)
    monkeypatch.setattr(ans, "parent_chunks", lambda client, coll, pid, lang: (None, [(0, pid)]))
    llm: Any = MagicMock()
    llm.chat = AsyncMock(side_effect=LLMError("HTTP 402: no credits"))
    with pytest.raises(LLMError, match="no credits"):
        asyncio.run(ans.answer("q", "en", [hit("dora#art-19")], llm=llm, model="m",
                               providers=[], temperature=0.0, max_tokens=10,
                               qdrant=MagicMock(), collection="c", budget=1500,
                               count=len))  # fmt: skip
    generator = next(o for o in fake.observations if o["name"] == "generator")
    assert generator["updates"][-1]["level"] == "ERROR"


def test_traces_are_named_and_attributes_do_nothing_when_off(monkeypatch: Any) -> None:
    named: list[dict[str, Any]] = []

    def propagate(**kw: Any) -> Any:
        named.append(kw)
        return MagicMock()

    monkeypatch.setattr(langfuse, "propagate_attributes", propagate)
    with tracing.attributes("question"):  # tracing off: no call at all
        pass
    assert named == []
    tracing.init(Settings(_env_file=None), client=FakeLangfuse())
    with tracing.attributes("question", metadata={"split": "dev"}):
        with tracing.trace("answer"):
            pass
    assert [n["trace_name"] for n in named] == ["reglens-question", "reglens-answer"]


def test_a_span_outside_a_trace_records_nothing() -> None:
    fake = FakeLangfuse()
    tracing.init(Settings(_env_file=None), client=fake)
    with tracing.span("rerank") as obs:  # e.g. retrieval evaluation: no question trace
        obs.update(output=[1])
    tracing.score_trace("grounded", 1)
    assert fake.observations == [] and fake.scores == {} and not obs.live


# ---------- output PII guard (API only) ----------


async def mask_alice(text: str, langue: str) -> tuple[str, dict[str, int]]:
    """A stand-in output guard that masks the name Alice Martin."""
    if "Alice Martin" not in text:
        return text, {}
    return text.replace("Alice Martin", "<PERSON>"), {"PERSON": text.count("Alice Martin")}


def complete_with_guard(reply: str) -> tuple[ans.Answer, Any]:
    llm: Any = MagicMock()
    llm.chat = AsyncMock(return_value=completion(reply))
    prepared = ans.Prepared("en", [ans.Source("S1", "dora", "dora#art-19", "en",
                                              "DORA, Art. 19", "Report incidents.")],
                            {"model": "m"}, {"context": 1.0})  # fmt: skip
    guard = AsyncMock(side_effect=mask_alice)

    async def run() -> ans.Answer:
        with tracing.trace("question"):
            return await ans.complete(prepared, llm, {}, guard=guard)

    return asyncio.run(run()), guard


def test_the_output_guard_masks_the_answer_before_it_is_traced_or_returned() -> None:
    fake = FakeLangfuse()
    tracing.init(Settings(_env_file=None), client=fake)
    result, guard = complete_with_guard("Ask Alice Martin, DORA Art. 19 [S1].")
    assert result.text == "Ask <PERSON>, DORA Art. 19 [S1]."
    assert result.pii_masked == {"PERSON": 1} and result.refused_by is None
    assert set(result.ms) == {"context", "pii_guard"}
    assert "pii_guard" in fake.names() and "Alice" not in repr(fake.observations)
    generator = next(o for o in fake.observations if o["name"] == "generator")
    assert generator["updates"][0]["output"] == result.text
    guard.assert_awaited_once()


def test_a_refusal_is_not_sent_to_the_output_guard() -> None:
    result, guard = complete_with_guard(ans.REFUSAL["en"])
    assert result.refused_by == "model" and result.pii_masked == {}
    guard.assert_not_awaited()


def test_without_a_guard_the_answer_is_unchanged() -> None:
    llm: Any = MagicMock()
    llm.chat = AsyncMock(return_value=completion("Ask Alice Martin [S1]."))
    prepared = ans.Prepared("en", [ans.Source("S1", "dora", "dora#art-19", "en", "DORA, Art. 19",
                                              "x")], {}, {"context": 1.0})  # fmt: skip
    result = asyncio.run(ans.complete(prepared, llm, {}))
    assert result.text == "Ask Alice Martin [S1]." and result.pii_masked == {}
    assert result.ms == {"context": 1.0}
