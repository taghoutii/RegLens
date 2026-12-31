"""Rewrite a follow-up question into a standalone one, for retrieval only (CONV-04b).

Decision C2 (docs/design_conversation_history.md) was settled by measurement, not by
argument: over the 26 follow-up turns of data/golden_set/followups.yaml, concatenating the
previous question gave source recall 0.375, *worse* than sending the follow-up untouched
(0.542), while the standalone form of the same questions reached 0.958. The split is
mechanical — prepending the old question helps when the follow-up carries no subject of its
own ("Which unit owns it?") and hurts when it already names its target ("What goes in the
intermediate report?", which then returns the parent article instead of the RTS). No
concatenation rule can tell those apart, so the question is rewritten instead.

Three rules the measurement imposes, and this module keeps:

  1. The rewrite may return the question **unchanged**. A follow-up that already carries its
     subject must not be touched; that is the case concatenation got wrong.
  2. On any failure — no key, timeout, budget, a refusal, an empty or absurd answer — it
     falls back to the **raw question** (0.542), never to concatenation (0.375). A rewrite
     is an optimisation; it must never be able to make retrieval worse than doing nothing.
  3. The result goes to the **retriever only**. The generator still receives what the user
     typed, so no answer is ever written against words the user did not say.

One short call: no sources in the prompt, one line out.
"""

import logging
import re

from reglens.generation.openrouter import Completion, OpenRouterClient

logger = logging.getLogger(__name__)

# A rewritten question is one line. Enough for a long article reference, far too little to
# start answering: a model that ignores the instruction is cut off and falls back.
MAX_TOKENS = 120
# Prior turns the rewrite may read. The answers are the expensive part of the prompt, so the
# history is cut to the questions plus a short head of each answer.
TURNS = 2
ANSWER_HEAD = 300
# A rewrite far longer than the question it replaces is a model that started answering.
MAX_GROWTH = 6

SYSTEM_PROMPT = """You rewrite the last question of a conversation so that it can be \
understood on its own, for a search over EU financial regulation.

Rules:
- Reply with the rewritten question only. No preamble, no explanation, no quotes.
- Keep the language of the last question (English or French).
- Resolve what the last question refers to: pronouns ("it", "they"), and references to an \
earlier subject ("and the deadlines?", "which unit owns it?").
- Keep every identifier the conversation gives (article numbers, act names, record ids \
such as INC-0010 or PRV-003), and add the ones the last question clearly implies.
- If the last question already stands on its own, repeat it unchanged. This includes a \
question that changes the subject: do not carry the old subject into it.
- Never answer the question. Never add facts the conversation does not contain."""

USER_TEMPLATE = """Conversation so far:
{history}

Last question: {question}"""

TURN_TEMPLATE = "Q: {question}\nA: {answer}"


def history_block(history: list[tuple[str, str]]) -> str:
    """The last TURNS exchanges, each answer cut to its first ANSWER_HEAD characters."""
    kept = history[-TURNS:]
    return "\n\n".join(TURN_TEMPLATE.format(question=q, answer=a[:ANSWER_HEAD]) for q, a in kept)


def messages(question: str, history: list[tuple[str, str]]) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": USER_TEMPLATE.format(history=history_block(history),
                                                         question=question)},
    ]  # fmt: skip


def clean(text: str) -> str:
    """One line, without the quotes or the "Rewritten question:" label a model may add."""
    line = text.strip().splitlines()[0] if text.strip() else ""
    line = re.sub(r"^\s*(rewritten|standalone)\s+question\s*:\s*", "", line, flags=re.IGNORECASE)
    return line.strip().strip('"').strip("'").strip()


def usable(rewritten: str, question: str) -> bool:
    """Whether the rewrite can be trusted with the search.

    Rejects the two ways this call goes wrong in practice: nothing usable came back, or the
    model started answering instead of rewriting (a paragraph where a question was asked
    for). Both fall back to the raw question, which is measured at 0.542.
    """
    if len(rewritten) < 3:
        return False
    return len(rewritten) <= max(MAX_GROWTH * len(question), 200)


def body(question: str, history: list[tuple[str, str]], *, model: str,
         providers: list[str], temperature: float) -> dict[str, object]:  # fmt: skip
    return OpenRouterClient.body(model=model, messages=messages(question, history),
                                 temperature=temperature, max_tokens=MAX_TOKENS,
                                 providers=providers)  # fmt: skip


async def standalone(question: str, history: list[tuple[str, str]], llm: OpenRouterClient,
                     *, model: str, providers: list[str],
                     temperature: float = 0.0) -> tuple[str, Completion | None]:  # fmt: skip
    """The question to search with, and the completion when a call was made.

    Never raises: every failure returns the question untouched, because a rewrite that
    cannot be made must not cost retrieval anything. With no history there is nothing to
    resolve, so no call is made at all — a first question never pays for this.
    """
    if not history:
        return question, None
    try:
        completion = await llm.chat(body(question, history, model=model, providers=providers,
                                         temperature=temperature))  # fmt: skip
    except Exception as e:  # deliberately everything, including LLMError, a budget stop
        # and a timeout: retrieval goes ahead with the raw question rather than failing.
        logger.warning("rewrite failed (%s), searching with the question as asked",
                       type(e).__name__)  # fmt: skip
        return question, None
    rewritten = clean(completion.text)
    if not usable(rewritten, question):
        logger.warning("rewrite unusable (%d characters), searching with the question as asked",
                       len(rewritten))  # fmt: skip
        return question, completion
    if rewritten != question:
        logger.info("rewritten for search: %r", rewritten)
    else:
        logger.info("question stands on its own, searching as asked")
    return rewritten, completion
