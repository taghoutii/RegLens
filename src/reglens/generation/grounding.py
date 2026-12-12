"""Grounding check after generation (code, no LLM call).

An answer is ungrounded when it states, outside the text of its sources:
  - an act + article ("DORA, Art. 72"), unless a source is that article or its text
    mentions it;
  - a date (normalised to YYYY-MM-DD);
  - a percentage ("0.2%", "0,2 %", "percent", "pour cent");
  - a number with a known unit (hours, business days, attempts, EUR, payments).
Both sides are normalised the same way (reglens/text_facts.py). An incident's computed
durations are in its source (the "Computed durations" line), so they count as present.
An ungrounded answer is replaced by the refusal sentence.

Limits: other kinds of claim (a rule stated in words) are not checked; days, months and
years are not in the unit list; an act outside the corpus is not recognised, so its
article numbers are not checked.
"""

import re
from collections.abc import Sequence

from reglens.text_facts import (
    ARTICLE,
    MARKER,
    UNITS,
    act_near,
    form_found,
    normalise,
    sentences,
    source_articles,
    source_quotes,
)

_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_PERCENT = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s?(?:%|percent\b|pour cent\b)")


def _numbers_with_units(text: str) -> list[tuple[str, str]]:
    """(number, unit key) pairs written number first, in normalised text: the number is not
    part of a date or time ("2025-04-27"), and the words between it and the unit (at most
    3) contain no other number."""
    out = []
    for key, synonyms in UNITS.items():
        units = "|".join(re.escape(u) for u in synonyms)
        pattern = rf"(?<![\d.:-])(\d+(?:\.\d+)?)\s+(?:[^\d\s]\S*\s+){{0,3}}?(?:{units})(?!\w)"
        out += [(m[1], key) for m in re.finditer(pattern, text)]
    return out


def grounding_check(answer: str, contexts: Sequence[str], aliases: dict[str, str]) -> list[str]:
    """The ungrounded items of an answer (empty: grounded). `contexts`: the source blocks
    as the generator read them (header line, then text); `aliases`: act name -> doc_id."""
    items: list[str] = []
    headers = set(source_articles(contexts).values())
    for sentence in sentences(answer):
        plain = MARKER.sub(lambda m: " " * len(m[0]), sentence)
        previous_end = 0
        for m in ARTICLE.finditer(plain):
            act = act_near(plain, m.start(), m.end(), previous_end, aliases)
            previous_end = m.end()
            if act is None or (act, m[1]) in headers:
                continue
            if not any(source_quotes(block, act, m[1], aliases) for block in contexts):
                items.append(f"article: {act} Art. {m[1]}")
    sources = normalise("\n".join(block.split("\n", 1)[-1] for block in contexts))
    text = normalise(answer)
    items += [f"date: {d}" for d in sorted(set(_DATE.findall(text))) if d not in sources]
    in_sources = set(_PERCENT.findall(sources))
    items += [f"percentage: {p}%" for p in sorted(set(_PERCENT.findall(text)))
              if p not in in_sources]  # fmt: skip
    items += [f"number: {n} {unit}" for n, unit in _numbers_with_units(text)
              if not form_found(f"{n} {unit}", sources)]  # fmt: skip
    return list(dict.fromkeys(items))
