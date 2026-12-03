"""Facts and article mentions found in text: shared by the answer pipeline (grounding
check) and the evaluation (key facts, citation check).

Normalisation: citation markers removed; ISO timestamps, numeric and EN/FR written dates
turned into YYYY-MM-DD; times into HH:MM; number words up to twenty-four into digits;
"4h" -> "4 h"; French decimal comma -> point. A form is then found:
  - "YYYY-MM-DD HH:MM": both the date and the time appear;
  - "<number> <unit>" with a known unit: the number, then a synonym of the unit at most
    3 words later ("10 consecutive failed attempts", "5 jours ouvrables", "4h"); or a
    synonym of the unit, then the number later in the same sentence with no other number
    in between ("attempts before blocking does not exceed five");
  - anything else (ids, names): the form itself, as whole words, ignoring case.

Article mentions: "Article 5", "art. 7(1)" with the act named closest to it (its short
name, its number or an alias), split into sentences.
"""

import re
from collections.abc import Sequence

from reglens.corpus.sources import Corpus
from reglens.ingestion.references import act_number_from_url

# ---------- normalisation and fact forms ----------

MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7,
    "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
    "juillet": 7, "août": 8, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11,
    "décembre": 12, "decembre": 12,
}  # fmt: skip
_EN_UNITS = ["two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
             "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
             "eighteen", "nineteen", "twenty"]  # fmt: skip
_FR_UNITS = ["deux", "trois", "quatre", "cinq", "six", "sept", "huit", "neuf", "dix", "onze",
             "douze", "treize", "quatorze", "quinze", "seize", "dix-sept", "dix-huit",
             "dix-neuf", "vingt"]  # fmt: skip
# "one" / "un" are left out: as articles they would turn into false numbers.
WORD_NUMBERS = {w: i for words in (_EN_UNITS, _FR_UNITS) for i, w in enumerate(words, 2)}
WORD_NUMBERS |= {f"twenty-{w}": 20 + i for i, w in enumerate(["one", "two", "three", "four"], 1)}
WORD_NUMBERS |= {f"vingt-{w}": 20 + i for i, w in
                 enumerate(["et-un", "deux", "trois", "quatre"], 1)}  # fmt: skip
UNITS = {
    "hours": ["hours", "hour", "h", "heures", "heure"],
    "business days": ["business days", "business day", "working days", "jours ouvrables",
                      "jours ouvrés", "jours ouvres"],
    "attempts": ["attempts", "attempt", "tentatives", "tentative"],
    "eur": ["eur", "euros", "euro", "€"],
    "payments": ["payments", "payment", "paiements", "paiement", "transactions"],
}  # fmt: skip

MARKER = re.compile(r"\[S\d+[^\]]*\]")
_MONTH = "|".join(sorted(MONTHS, key=len, reverse=True))
_WORD_NUMBER = re.compile(
    r"(?<![\w-])(" + "|".join(sorted(map(re.escape, WORD_NUMBERS), key=len, reverse=True))
    + r")(?![\w-])"
)  # fmt: skip
_DATETIME_FORM = re.compile(r"^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2})$")
_NUMBER_FORM = re.compile(r"^(\d+(?:\.\d+)?) (.+)$")


def normalise(text: str) -> str:
    t = MARKER.sub(" ", text).lower()
    t = re.sub(r"(\d{4}-\d{2}-\d{2})t(\d{2}:\d{2})(?::\d{2})?z?", r"\1 \2", t)
    t = re.sub(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b",
               lambda m: f"{m[3]}-{int(m[2]):02d}-{int(m[1]):02d}", t)  # fmt: skip
    t = re.sub(rf"\b(\d{{1,2}})(?:er)?\s+({_MONTH})\s+(\d{{4}})\b",
               lambda m: f"{m[3]}-{MONTHS[m[2]]:02d}-{int(m[1]):02d}", t)  # fmt: skip
    t = re.sub(rf"\b({_MONTH})\s+(\d{{1,2}}),?\s+(\d{{4}})\b",
               lambda m: f"{m[3]}-{MONTHS[m[1]]:02d}-{int(m[2]):02d}", t)  # fmt: skip
    t = re.sub(r"\b(\d{1,2})\s?(?:h|:)\s?(\d{2})\b", lambda m: f"{int(m[1]):02d}:{m[2]}", t)
    t = _WORD_NUMBER.sub(lambda m: str(WORD_NUMBERS[m[1]]), t)
    t = re.sub(r"(\d)-(?=[a-zà-ÿ])", r"\1 ", t)  # "4-hour" -> "4 hour"
    t = re.sub(r"(\d)(?=[a-zà-ÿ€])", r"\1 ", t)  # "4h" -> "4 h", "50€" -> "50 €"
    t = re.sub(r"(\d),(\d)", r"\1.\2", t)  # French decimal comma
    return re.sub(r"\s+", " ", t)


def _word(form: str) -> str:
    return rf"(?<![\w-]){re.escape(form)}(?![\w-])"


def form_found(form: str, normalised_text: str) -> bool:
    f = form.lower().strip()
    text = normalised_text
    if m := _DATETIME_FORM.match(f):
        return bool(re.search(_word(m[1]), text) and re.search(_word(m[2]), text))
    if (m := _NUMBER_FORM.match(f)) and m[2] in UNITS:
        units = "|".join(re.escape(u) for u in UNITS[m[2]])
        # not part of a bigger or decimal number; a full stop after it ends the sentence
        number = rf"(?<!\d)(?<!\d\.){re.escape(m[1])}(?!\d|\.\d)"
        after = rf"{number}\s+(?:\S+\s+){{0,3}}?(?:{units})(?!\w)"
        # unit first: the number later in the same sentence, no other number in between
        before = rf"(?<!\w)(?:{units})(?!\w)[^\d.!?;\n]*?{number}"
        return bool(re.search(after, text) or re.search(before, text))
    return bool(re.search(_word(normalise(f).strip()), text))


# ---------- article mentions ----------

ARTICLE = re.compile(r"\b(?:articles?|art\.?)\s*(\d+)", re.IGNORECASE)
_HEADER = re.compile(
    r"^\[(S\d+)\] .*?, (Art\.|Annex|Recital) (\S+)(?: \(excerpt\))? \(([^,]+), (?:en|fr)\)"
)
# A sentence ends at a line break, or at ". " before a capital, except after the number
# that opens a numbered list item ("1. Protection ...").
_SENTENCE = re.compile(r"(?<=[.!?])(?<!^\d\.)(?<!^\d\d\.)\s+(?=[A-ZÀ-Ý])|\n+", re.MULTILINE)
_WINDOW_BEFORE, _WINDOW_AFTER = 60, 30

# Names the answers use besides the short name and the act number (EN and FR).
EXTRA_ALIASES = {
    "psd2": ["DSP2"], "emd2": ["DME2", "E-Money Directive"], "gdpr": ["RGPD"],
    "psd2_rts_sca": ["SCA RTS", "RTS SCA"], "ai_act": ["AI Act", "règlement IA"],
}  # fmt: skip


def act_aliases(corpus: Corpus) -> dict[str, str]:
    """alias -> doc_id: the short name ("RTS 2025/301"), the act number ("2025/301"), and
    EXTRA_ALIASES."""
    out: dict[str, str] = {}
    for src in corpus.regulations:
        names = [src.short_name] if src.short_name else []
        url = str(next(iter(src.urls.values()))) if src.urls else str(src.url or "")
        number = act_number_from_url(url)
        names += [number] if number else []
        names += EXTRA_ALIASES.get(src.id, [])
        out |= {name: src.id for name in names}
    return out


def source_articles(contexts: Sequence[str]) -> dict[str, tuple[str, str]]:
    """label -> (doc_id, article number) for the sources that are articles."""
    out: dict[str, tuple[str, str]] = {}
    for block in contexts:
        m = _HEADER.match(block.splitlines()[0] if block else "")
        if m and m[2] == "Art.":
            out[m[1]] = (m[4], m[3])
    return out


def sentences(text: str) -> list[str]:
    # A marker written after the full stop belongs to the sentence before it.
    text = re.sub(r"([.!?])\s*((?:\[S\d+[^\]]*\]\s*)+)", r" \2\1 ", text)
    return [s.strip() for s in _SENTENCE.split(text) if s.strip()]


def act_near(sentence: str, start: int, end: int, lower_bound: int,
             aliases: dict[str, str]) -> str | None:  # fmt: skip
    """The act named closest to an article mention (before it, or right after it)."""
    best: tuple[int, int, str] | None = None  # (distance, -length, doc_id)
    lo = max(lower_bound, start - _WINDOW_BEFORE)
    hi = min(len(sentence), end + _WINDOW_AFTER)
    for alias, doc_id in aliases.items():
        for m in re.finditer(rf"(?<![\w/]){re.escape(alias)}(?![\w/])", sentence[lo:hi]):
            a, b = lo + m.start(), lo + m.end()
            distance = start - b if b <= start else a - end if a >= end else 0
            candidate = (distance, -len(alias), doc_id)
            if best is None or candidate < best:
                best = candidate
    return best[2] if best else None


def source_quotes(block: str, act: str, article: str, aliases: dict[str, str]) -> bool:
    """Whether a source's text itself mentions this act and article."""
    names = [alias for alias, doc_id in aliases.items() if doc_id == act]
    body = block.split("\n", 1)[-1]
    return any(re.search(rf"(?<![\w/]){re.escape(n)}(?![\w/])", body) for n in names) and \
        bool(re.search(rf"\b(?:articles?|art\.?)\s*{article}\b", body, re.IGNORECASE))  # fmt: skip
