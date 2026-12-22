"""The API's PII guard: masking of the question and the answer, the filter for legal
references, and the counts per entity type.

The analyzer is replaced by a stub that "detects" given spans, so no spaCy model is needed;
the real anonymizer does the replacement.
"""

import asyncio
import re
import threading
from typing import Any

from presidio_analyzer import RecognizerResult
from presidio_anonymizer import AnonymizerEngine

from reglens.api.pii_guard import PiiGuard, is_reference, reference_words
from reglens.ingestion.pii import PiiMasker, cannot_be_a_name

ACTS = ["DORA", "GDPR", "SCA RTS", "RTS 2025/301", "E-Money Directive"]


class StubMasker(PiiMasker):
    """Detects each (entity type, span) of `spans` at every place it appears."""

    def __init__(self, spans: list[tuple[str, str]]) -> None:  # no analyzer, no model
        self.anonymizer = AnonymizerEngine()  # type: ignore[no-untyped-call]
        self.spans = spans
        self.threads: list[str] = []

    def find_many(
        self, texts: list[str], language: Any, *, filtered: bool = True
    ) -> list[list[Any]]:
        self.threads.append(threading.current_thread().name)
        out = []
        for t in texts:
            found = []
            for entity, span in self.spans:
                found += [RecognizerResult(entity, m.start(), m.end(), 0.85)
                          for m in re.finditer(re.escape(span), t)]  # fmt: skip
            out.append(found)
        return out


def guard(*spans: tuple[str, str]) -> PiiGuard:
    return PiiGuard(StubMasker(list(spans)), ACTS)


def test_legal_references_are_recognised_and_names_are_not() -> None:
    words = reference_words(ACTS)
    for span in ["DORA Art", "Art", "SCA RTS", "GDPR Article", "Chapter III", "RTS 2025/301"]:
        assert is_reference(span, words), span
    for span in ["Alice Martin", "Art Garfunkel", "Dora Lambert", "Martin"]:
        assert not is_reference(span, words), span


def test_the_answer_keeps_its_references_and_masks_a_name() -> None:
    text = "DORA Art. 19(1) applies (Art. 6(1)(b) GDPR); ask Alice Martin [S1]."
    g = guard(("PERSON", "DORA Art"), ("PERSON", "Art"), ("PERSON", "Alice Martin"),
              ("EMAIL_ADDRESS", "absent@example.org"))  # fmt: skip
    masked, counts = g.mask(text, "en")
    assert masked == "DORA Art. 19(1) applies (Art. 6(1)(b) GDPR); ask <PERSON> [S1]."
    assert counts == {"PERSON": 1}


def test_an_answer_without_personal_data_is_returned_unchanged() -> None:
    text = "The notification is due within 4 hours [S1]."
    assert guard(("PERSON", "DORA Art")).mask(text, "en") == (text, {})


def test_other_entities_are_masked_and_counted_per_type() -> None:
    text = "Write to a.b@corp.example or call +44 20 7946 0958 [S2]."
    g = guard(("EMAIL_ADDRESS", "a.b@corp.example"), ("PHONE_NUMBER", "+44 20 7946 0958"))
    masked, counts = g.mask(text, "en")
    assert masked == "Write to <EMAIL_ADDRESS> or call <PHONE_NUMBER> [S2]."
    assert counts == {"EMAIL_ADDRESS": 1, "PHONE_NUMBER": 1}


def test_a_question_keeps_its_act_reference_and_loses_the_name() -> None:
    g = guard(("PERSON", "John Smith"), ("PERSON", "DORA Art"))

    async def masked() -> tuple[str, dict[str, int]]:
        return await g.question("John Smith asks: what does DORA Art. 19(1) require?", "en")

    assert asyncio.run(masked()) == \
        ("<PERSON> asks: what does DORA Art. 19(1) require?", {"PERSON": 1})  # fmt: skip
    g.close()


def test_ids_in_a_question_cannot_be_read_as_names() -> None:
    # the ingestion filter keeps INC/PRV/POL ids out of PERSON spans (NER read INC-0072
    # as a name in a golden question), so masking never removes an id
    for span in ["INC-0072", "PRV-003", "POL-005", "INC-0010 Alice"]:
        assert cannot_be_a_name(span), span


def test_presidio_runs_on_the_guard_thread() -> None:
    g = guard(("PERSON", "Alice Martin"))

    async def both() -> None:
        await g.question("Did Alice Martin report it?", "en")
        await g.answer("Ask Alice Martin [S1].", "en")

    asyncio.run(both())
    g.close()
    masker = g.masker
    assert isinstance(masker, StubMasker)
    assert len(masker.threads) == 2 and all(t.startswith("pii") for t in masker.threads)
