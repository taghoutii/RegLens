"""PII masking in the API: the question before anything uses it, the answer before it is sent.

Both use the ingestion masker (reglens/ingestion/pii.py: same entities, recognizers,
filters and score threshold) and its `<ENTITY_TYPE>` placeholders, so a masked question
or answer looks like the masked corpus.

Both add one filter for legal references: a PERSON span is dropped when each of its
words is a legal structure word, the abbreviation "Art", the name of an act of the corpus
(DORA, GDPR, SCA RTS...) or a Roman numeral or number. spaCy reads "DORA Art" (in "DORA
Art. 19(1)") and "Art" (in "(Art. 6(1)(b) GDPR)") as names. The rule was built on the dev
answer dev-log-03; two test answers (test-reg-01, test-fac-11) only confirm it; it changes
no golden question (results/EXPERIMENTS.md, "Masking in the API").

- Question: masked before retrieval, the LLM, tracing and logging; the original question
  is used nowhere else.
- Conversation history: every earlier question and answer the client sends is masked the
  same way, before the follow-up rewrite and the generator see it. A client that sends
  back an answer we already masked masks nothing twice; one that sends its own text is
  masked like a question.
- Answer: masked before it is traced, checked or sent; the answer is still sent and the
  counts per entity type are reported to the client.

Every Presidio call runs on one worker thread of its own: it never blocks the event loop,
never waits behind another question's reranking, and the analyzer is never called from
two threads at once.
"""

import asyncio
import contextvars
import re
from collections import Counter
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, cast

from reglens.corpus.sources import Language
from reglens.ingestion.pii import _ROMAN_OR_NUMBER, LEGAL_STRUCTURE_WORDS, PiiMasker

Masked = tuple[str, dict[str, int]]  # (masked text, spans masked per entity type)
# (masked (question, answer) turns, spans masked per entity type over all of them)
MaskedTurns = tuple[list[tuple[str, str]], dict[str, int]]

_SPLIT = re.compile(r"[\s().,;:\[\]]+")


def reference_words(act_names: Iterable[str]) -> frozenset[str]:
    """Lowercase words that make up a legal reference: structure words, "art" and the
    words of every act name ("SCA RTS" -> "sca", "rts")."""
    words = set(LEGAL_STRUCTURE_WORDS) | {"art"}
    for name in act_names:
        words |= {w.lower() for w in _SPLIT.split(name) if w}
    return frozenset(words)


def is_reference(span: str, words: frozenset[str]) -> bool:
    """True when every word of the span is a reference word, a Roman numeral or a number."""
    parts = [w for w in _SPLIT.split(span) if w]
    return bool(parts) and all(w.lower() in words or _ROMAN_OR_NUMBER.match(w) for w in parts)


class PiiGuard:
    def __init__(self, masker: PiiMasker, act_names: Iterable[str]) -> None:
        self.masker = masker
        self.words = reference_words(act_names)
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pii")

    def mask(self, text: str, language: str) -> Masked:
        """The text with every span found masked, legal references excepted."""
        found = [r for r in self.masker.find(text, cast(Language, language))
                 if not self.drops(text, r)]  # fmt: skip
        if not found:
            return text, {}
        anonymized = self.masker.anonymizer.anonymize(text=text, analyzer_results=found)
        return str(anonymized.text), dict(Counter(i.entity_type for i in anonymized.items))

    def drops(self, text: str, result: Any) -> bool:
        """The reference filter: a PERSON span that is a legal reference ("DORA Art")."""
        return result.entity_type == "PERSON" and is_reference(
            text[result.start : result.end], self.words
        )

    async def _run(self, fn: Callable[[str, str], Masked], text: str, language: str) -> Masked:
        """On the guard's thread, in a copy of the caller's context (open trace included)."""
        ctx = contextvars.copy_context()
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self.executor, ctx.run, fn, text, language)

    async def question(self, text: str, language: str) -> Masked:
        return await self._run(self.mask, text, language)

    def mask_turns(self, pairs: list[tuple[str, str]], language: str) -> MaskedTurns:
        """Every question and answer of the history masked, and the counts over all of them."""
        masked: list[tuple[str, str]] = []
        counts: Counter[str] = Counter()
        for question, answer in pairs:
            q, cq = self.mask(question, language)
            a, ca = self.mask(answer, language)
            counts.update(cq)
            counts.update(ca)
            masked.append((q, a))
        return masked, dict(counts)

    async def turns(self, pairs: list[tuple[str, str]], language: str) -> MaskedTurns:
        """The history masked, on the guard's thread in one submission.

        Every turn is masked in the same call rather than one `question` call per text:
        the guard has a single worker, so eight awaits would be eight round trips through
        the loop behind any other question's masking. The texts are masked separately, so
        a placeholder never merges two turns.
        """
        if not pairs:
            return [], {}
        ctx = contextvars.copy_context()
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self.executor, ctx.run, self.mask_turns,
                                          pairs, language)  # fmt: skip

    async def answer(self, text: str, language: str) -> Masked:
        return await self._run(self.mask, text, language)

    def close(self) -> None:
        self.executor.shutdown(wait=False, cancel_futures=True)
