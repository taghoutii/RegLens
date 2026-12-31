"""The follow-up rewrite (CONV-04b, reglens/generation/rewrite.py).

What matters here is not that the rewrite is good — that is measured, not tested — but that
it can never make retrieval worse than sending the question untouched. Decision C2 was
settled on numbers: the raw follow-up scores source recall 0.542 and concatenation 0.375, so
every failure path has to land on the raw question. These tests pin that down.
"""

import asyncio
from typing import Any

import pytest

from reglens.generation.openrouter import Completion, LLMError
from reglens.generation.rewrite import (
    ANSWER_HEAD,
    TURNS,
    clean,
    history_block,
    messages,
    standalone,
    usable,
)

QUESTION = "And to the data subject?"
HISTORY = [("When must a breach be notified to the supervisory authority?", "Without undue delay.")]


def completion(text: str) -> Completion:
    return Completion(text=text, model="m", provider=None, input_tokens=1, output_tokens=1,
                      cost_usd=0.0001, latency_seconds=0.1, attempts=1, cached=False)  # fmt: skip


class FakeLLM:
    """Stands in for OpenRouterClient.chat."""

    def __init__(self, text: str = "", error: Exception | None = None) -> None:
        self.text, self.error, self.calls = text, error, 0

    async def chat(self, body: dict[str, Any]) -> Completion:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return completion(self.text)


# ---------- cleaning what the model sends back ----------


@pytest.mark.parametrize("text, expected", [
    ("When must a breach be communicated?", "When must a breach be communicated?"),
    ('"When must a breach be communicated?"', "When must a breach be communicated?"),
    ("Rewritten question: When must it be communicated?", "When must it be communicated?"),
    ("standalone question: When must it be communicated?", "When must it be communicated?"),
    ("When must it be communicated?\nThis resolves 'it'.", "When must it be communicated?"),
    ("  padded?  ", "padded?"),
    ("", ""),
])  # fmt: skip
def test_the_reply_is_cut_to_one_clean_question(text: str, expected: str) -> None:
    assert clean(text) == expected


# ---------- what counts as usable ----------


def test_a_plausible_rewrite_is_usable() -> None:
    assert usable("When must a breach be communicated to the data subject?", QUESTION)


def test_an_empty_or_tiny_rewrite_is_not_usable() -> None:
    assert not usable("", QUESTION)
    assert not usable("?", QUESTION)


def test_an_answer_instead_of_a_question_is_not_usable() -> None:
    """The failure that matters: the model answers rather than rewriting. A paragraph where
    a question was asked for must not reach the retriever."""
    assert not usable("Under Article 34 GDPR, the controller shall communicate the breach "
                      "to the data subject without undue delay when it is likely to result "
                      "in a high risk to the rights and freedoms of natural persons, and "
                      "the communication shall describe in clear and plain language the "
                      "nature of the personal data breach.", QUESTION)  # fmt: skip


def test_a_long_rewrite_of_a_long_question_is_still_usable() -> None:
    """The limit is relative to the question, with a floor, so a long question may have a
    long standalone form."""
    long_question = "x" * 150
    assert usable("y" * 200, long_question)


# ---------- the prompt ----------


def test_only_the_last_turns_are_sent_and_answers_are_cut() -> None:
    history = [(f"Question {i}?", "A" * (ANSWER_HEAD + 50)) for i in range(TURNS + 2)]
    block = history_block(history)
    assert "Question 0?" not in block  # dropped: older than TURNS
    assert f"Question {TURNS + 1}?" in block
    assert "A" * ANSWER_HEAD in block
    assert "A" * (ANSWER_HEAD + 1) not in block


def test_the_prompt_carries_the_history_and_the_question() -> None:
    sent = messages(QUESTION, HISTORY)
    assert [m["role"] for m in sent] == ["system", "user"]
    assert QUESTION in sent[1]["content"]
    assert HISTORY[0][0] in sent[1]["content"]
    assert "rewrite" in sent[0]["content"].lower()


# ---------- the rule that matters: never worse than the raw question ----------


def test_a_first_question_is_never_sent_for_rewriting() -> None:
    """No history, nothing to resolve: a first question must not pay for a call."""
    llm = FakeLLM("should not be used")
    text, used = asyncio.run(standalone(QUESTION, [], llm, model="m", providers=[]))  # type: ignore[arg-type]
    assert text == QUESTION
    assert used is None
    assert llm.calls == 0


def test_a_good_rewrite_is_used() -> None:
    llm = FakeLLM("When must a breach be communicated to the data subject?")
    text, used = asyncio.run(standalone(QUESTION, HISTORY, llm, model="m", providers=[]))  # type: ignore[arg-type]
    assert text == "When must a breach be communicated to the data subject?"
    assert used is not None
    assert llm.calls == 1


@pytest.mark.parametrize("error", [
    LLMError("no key"),
    TimeoutError("too slow"),
    RuntimeError("budget"),
])  # fmt: skip
def test_any_failure_falls_back_to_the_question_as_asked(error: Exception) -> None:
    """Never concatenation (0.375), never an exception: the raw question (0.542)."""
    llm = FakeLLM(error=error)
    text, used = asyncio.run(standalone(QUESTION, HISTORY, llm, model="m", providers=[]))  # type: ignore[arg-type]
    assert text == QUESTION
    assert used is None


@pytest.mark.parametrize(
    "reply", ["", "?", "Under Article 34 GDPR, the controller shall " + "x" * 300]
)
def test_an_unusable_reply_falls_back_to_the_question_as_asked(reply: str) -> None:
    llm = FakeLLM(reply)
    text, _ = asyncio.run(standalone(QUESTION, HISTORY, llm, model="m", providers=[]))  # type: ignore[arg-type]
    assert text == QUESTION


def test_a_self_contained_follow_up_may_come_back_unchanged() -> None:
    """The case concatenation got wrong: a question that already names its target is left
    alone rather than having the old subject glued to it."""
    asked = "Forget incidents. What are the safeguarding requirements for client funds?"
    llm = FakeLLM(asked)
    text, _ = asyncio.run(standalone(asked, HISTORY, llm, model="m", providers=[]))  # type: ignore[arg-type]
    assert text == asked


def test_the_history_never_reaches_the_retrieval_text_by_itself() -> None:
    """Whatever happens, the text used for the search is either the rewrite or the question:
    the previous question is never glued on, because that measured worse than doing nothing.
    """
    for llm in (FakeLLM(""), FakeLLM(error=LLMError("x")), FakeLLM("A rewrite?")):
        text, _ = asyncio.run(standalone(QUESTION, HISTORY, llm, model="m", providers=[]))  # type: ignore[arg-type]
        assert HISTORY[0][0] not in text
