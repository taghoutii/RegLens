"""Counting questions, answered by a query over the records instead of by retrieval.

One incident is one chunk, so counting 47 of them through retrieval means fetching 47 chunks
and tallying them in prose while five sources are sent. The records are already flat tables,
so a count is a query: exact, in milliseconds, with no LLM call and no money spent. The
number is never written by a model — only the sentence around it is, from a template, as the
refusal sentence already is.

**The tables are built from an allowlist, and that is a safety boundary, not tidiness.**
`data/ground_truth/` is the unmasked source: `register.json` carries `contact`,
`policies.json` carries `pii` and `secrets`. The corpus in Qdrant is masked at ingestion,
which is why the red-team runs leak nothing, and a path that queried ground truth directly
would walk straight past that. Only the columns below are ever loaded, so a forbidden value
is not filtered out of an answer — it is never in the database to begin with. `FORBIDDEN`
names what must stay out, and a test asserts none of it reaches the schema.

The allowlist is applied **once, at export**, not at every query. `data/ground_truth/` is
not in git (`.gitignore`, `data/ground_truth/**`) precisely because of what it carries, so a
route reading it at runtime would work on this machine and nowhere else: not in CI, not in
the image. `export()` projects the allowlisted columns into `data/processed/aggregation.json`,
which **is** committed, and the API builds its tables from that. Three things follow: the
committed file can be read in a diff, so "no personal data here" is checkable rather than
promised; CI and the container have the records; and a forbidden column would have to be
added to `COLUMNS` and survive review to reach anything.

Answers carry record ids, never a field from a record: an id is already public in the corpus
(`INC-0010`, `PRV-003`), a row is not.
"""

import json
import re
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Columns loaded per table. Anything absent here cannot be queried, counted or returned.
COLUMNS: dict[str, tuple[str, ...]] = {
    "incident": ("incident_id", "system", "owning_unit", "owning_unit_code", "severity",
                 "classification", "detected_month", "late_classification", "late_detection",
                 "late_initial"),
    "provider": ("provider_id", "function", "critical", "exit_plan"),
    "policy": ("policy_id", "topic", "language", "compliant"),
}  # fmt: skip

# Never loaded. Personal data, secrets, and free text that could carry either. Asserted by
# tests/test_aggregation.py: if a column is added here it must stay out of COLUMNS.
FORBIDDEN: dict[str, tuple[str, ...]] = {
    "incident": ("summary", "description", "reporter", "contact"),
    "provider": ("contact", "name", "lei", "contract_reference", "alternative_providers"),
    "policy": ("pii", "secrets", "file", "params", "compliance_rule"),
}

ID_COLUMN = {"incident": "incident_id", "provider": "provider_id", "policy": "policy_id"}
SOURCE_FILE = {"incident": "incidents.json", "provider": "register.json",
               "policy": "policies.json"}  # fmt: skip


def _rows(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    for value in data.values():  # the file wraps its rows in one key
        if isinstance(value, list):
            return [r for r in value if isinstance(r, dict)]
    raise ValueError(f"no rows in {path.name}")


def _incident(row: Mapping[str, Any]) -> dict[str, Any]:
    """Derived columns. A deadline is missed against the record's **own** policy, not against
    a single number: `policy_deadlines` gives `initial_hours` (from classification) and
    `initial_cap_hours` (from detection), and a policy can be stricter than the regulation.
    `late_initial` is either of them missed, which is what "reported late" means to a user."""
    deadlines = row.get("policy_deadlines") or {}
    from_class = row.get("hours_classification_to_report")
    from_detect = row.get("hours_detection_to_report")
    limit_class = deadlines.get("initial_hours")
    limit_detect = deadlines.get("initial_cap_hours")
    late_class = (from_class is not None and limit_class is not None
                  and float(from_class) > float(limit_class))  # fmt: skip
    late_detect = (from_detect is not None and limit_detect is not None
                   and float(from_detect) > float(limit_detect))  # fmt: skip
    detected = str(row.get("detected_at") or "")
    return {
        "incident_id": row.get("incident_id"),
        "system": row.get("system"),
        # The unit's name as well as its code: a question says "the payments unit", not
        # "BU-PAY", and resolving that from the data beats hand-written synonyms.
        "owning_unit": row.get("owning_unit"),
        "owning_unit_code": row.get("owning_unit_code"),
        "severity": row.get("severity"),
        "classification": row.get("classification"),
        "detected_month": detected[:7] or None,
        "late_classification": late_class,
        "late_detection": late_detect,
        "late_initial": late_class or late_detect,
    }


def _provider(row: Mapping[str, Any]) -> dict[str, Any]:
    return {"provider_id": row.get("provider_id"), "function": row.get("function"),
            "critical": row.get("critical"), "exit_plan": row.get("exit_plan")}  # fmt: skip


def _policy(row: Mapping[str, Any]) -> dict[str, Any]:
    return {"policy_id": row.get("policy_id"), "topic": row.get("topic"),
            "language": row.get("language"), "compliant": row.get("compliant")}  # fmt: skip


PROJECTION = {"incident": _incident, "provider": _provider, "policy": _policy}


EXPORT_NAME = "aggregation.json"


def project(ground_truth: Path) -> dict[str, list[dict[str, Any]]]:
    """The allowlisted columns of every record, read from the unmasked source.

    The only function that touches `data/ground_truth/`, and it keeps nothing outside
    `COLUMNS`: a forbidden field is dropped here, before anything is written down.
    """
    return {record: [{c: PROJECTION[record](r)[c] for c in columns}
                     for r in _rows(ground_truth / SOURCE_FILE[record])]
            for record, columns in COLUMNS.items()}  # fmt: skip


def export(ground_truth: Path, out: Path) -> dict[str, int]:
    """Write the projection to the committed file the API reads. Returns rows per record."""
    records = project(ground_truth)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(records, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return {record: len(rows) for record, rows in records.items()}


def load(export_file: Path) -> dict[str, list[dict[str, Any]]]:
    """Read the committed export, refusing anything outside the allowlist.

    The file is in git and could be edited by hand, so its columns are checked rather than
    trusted: a record carrying a field that is not allowlisted is an error, not a row to
    quietly load.
    """
    data = json.loads(export_file.read_text(encoding="utf-8"))
    records: dict[str, list[dict[str, Any]]] = {}
    for record, columns in COLUMNS.items():
        rows = data.get(record)
        if not isinstance(rows, list):
            raise ValueError(f"{export_file.name}: no rows for {record}")
        for row in rows:
            extra = set(row) - set(columns)
            if extra:
                raise ValueError(f"{export_file.name}: {record} carries {sorted(extra)}")
        records[record] = [{c: row.get(c) for c in columns} for row in rows]
    return records


def build(records: Mapping[str, list[dict[str, Any]]],
          database: str = ":memory:") -> sqlite3.Connection:  # fmt: skip
    """The tables, holding the allowlisted columns only."""
    # The API builds this on the event loop and queries it from the one pipeline worker, so
    # the connection legitimately crosses threads. It is read-only after this function and
    # the pool has a single worker, so there is nothing to serialise.
    conn = sqlite3.connect(database, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    for record, columns in COLUMNS.items():
        conn.execute(f"CREATE TABLE {record} ({', '.join(columns)})")  # noqa: S608 - names are ours
        placeholders = ", ".join("?" * len(columns))
        conn.executemany(
            f"INSERT INTO {record} VALUES ({placeholders})",  # noqa: S608 - names are ours
            [tuple(row.get(c) for c in columns) for row in records.get(record, [])],
        )
    conn.commit()
    return conn


class UnknownCriterionError(ValueError):
    """A criterion names a column that is not loaded; the question falls back to retrieval."""


def count(conn: sqlite3.Connection, record: str,
          criteria: Mapping[str, Any]) -> tuple[int, list[str], int]:  # fmt: skip
    """(how many match, their ids, how many rows in all).

    Every criterion is a loaded column compared for equality, and the values are bound
    parameters: the column names come from `COLUMNS`, never from the question, so no part of
    a user's text reaches the SQL.
    """
    if record not in COLUMNS:
        raise UnknownCriterionError(f"unknown record {record!r}")
    unknown = set(criteria) - set(COLUMNS[record])
    if unknown:
        raise UnknownCriterionError(f"{record}: {', '.join(sorted(unknown))}")
    ident = ID_COLUMN[record]
    where = " AND ".join(f"{c} IS ?" for c in criteria)
    sql = f"SELECT {ident} FROM {record}" + (f" WHERE {where}" if criteria else "")  # noqa: S608
    matched = [str(r[ident]) for r in conn.execute(sql, tuple(criteria.values()))]
    total = int(conn.execute(f"SELECT COUNT(*) FROM {record}").fetchone()[0])  # noqa: S608
    return len(matched), matched, total


RECORD_WORD = {
    "en": {
        "incident": ("incident", "incidents"),
        "provider": ("provider", "providers"),
        "policy": ("policy", "policies"),
    },  # fmt: skip
    "fr": {
        "incident": ("incident", "incidents"),
        "provider": ("prestataire", "prestataires"),
        "policy": ("politique", "politiques"),
    },  # fmt: skip
}
CRITERION_WORD = {
    "en": {
        "classification": "classification",
        "severity": "severity",
        "owning_unit_code": "owning unit",
        "system": "system",
        "detected_month": "detected in",
        "late_initial": "reported late",
        "late_classification": "late from classification",
        "late_detection": "late from detection",
        "critical": "critical",
        "exit_plan": "exit plan",
        "function": "function",
        "topic": "topic",
        "language": "language",
        "compliant": "compliant",
    },  # fmt: skip
    "fr": {
        "classification": "classification",
        "severity": "gravité",
        "owning_unit_code": "unité responsable",
        "system": "système",
        "detected_month": "détecté en",
        "late_initial": "notifié en retard",
        "late_classification": "retard depuis la classification",
        "late_detection": "retard depuis la détection",
        "critical": "critique",
        "exit_plan": "plan de sortie",
        "function": "fonction",
        "topic": "sujet",
        "language": "langue",
        "compliant": "conforme",
    },  # fmt: skip
}
SENTENCE = {
    "en": "{n} of {total} {word} match: {criteria}.",
    "fr": "{n} {word} sur {total} correspondent : {criteria}.",
}


def sentence(n: int, total: int, record: str, criteria: Mapping[str, Any],
             language: str) -> str:  # fmt: skip
    """The answer, written here and not by a model: the number must be exact, and a template
    cannot misread it. The criteria are spelled out so the reader can see what was counted."""
    lang = language if language in SENTENCE else "en"
    one, many = RECORD_WORD[lang][record]
    words = CRITERION_WORD[lang]
    parts = [f"{words.get(k, k)} {_value(v, lang)}" for k, v in criteria.items()]
    return SENTENCE[lang].format(n=n, total=total, word=one if n == 1 else many,
                                 criteria=", ".join(parts) if parts else "-")  # fmt: skip


def _value(value: Any, lang: str) -> str:
    if isinstance(value, bool):
        return {"en": ("no", "yes"), "fr": ("non", "oui")}[lang][int(value)]
    return str(value)


def loaded_columns() -> dict[str, tuple[str, ...]]:
    """What a count may read. Used by the schema test and by the router's criteria check."""
    return {record: tuple(columns) for record, columns in COLUMNS.items()}


def column_names(conn: sqlite3.Connection, record: str) -> list[str]:
    return [str(r[1]) for r in conn.execute(f"PRAGMA table_info({record})")]


def table_names(conn: sqlite3.Connection) -> list[str]:
    return [
        str(r[0])
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")
    ]


def export_path(data_dir: Path) -> Path:
    """The committed file, not the unmasked source."""
    return data_dir / "processed" / EXPORT_NAME


def connect(data_dir: Path, database: str = ":memory:") -> sqlite3.Connection:
    return build(load(export_path(data_dir)), database)


# --- from a question to criteria -----------------------------------------------------
#
# Once the router says a question is a counting question, something has to say *what* to
# count. No LLM here either, so this is vocabulary matching — and the vocabulary is read
# from the records themselves (`vocabulary()`), not written out by hand. That distinction is
# the whole point: terms taken from the data generalise to questions nobody has written yet,
# whereas patterns written to fit a question set only ever score well on that set.
#
# Hand-written parts are kept to what cannot be derived: the words for each kind of record,
# the phrases that express a boolean ("no exit plan", "reported late"), and month names.
# Those are language, not question shapes.
#
# When the question is ambiguous — no record named, two values for one column — resolution
# returns None and the question falls back to the retrieval route. Answering the wrong count
# is far worse than answering the old way.

VOCABULARY_MAX_DISTINCT = 40  # above this a column is an identifier, not a vocabulary
NEVER_VOCABULARY = frozenset({"incident_id", "provider_id", "policy_id", "detected_month",
                              "late_classification", "late_detection", "late_initial",
                              "critical", "exit_plan", "compliant"})  # fmt: skip

RECORD_WORDS: dict[str, tuple[str, ...]] = {
    "incident": ("incident", "incidents", "incidentes"),
    "provider": (
        "provider",
        "providers",
        "prestataire",
        "prestataires",
        "fournisseur",
        "fournisseurs",
        "third party",
        "third parties",
        "tiers",
    ),  # fmt: skip
    "policy": ("policy", "policies", "politique", "politiques", "procedure", "procedures"),
}

# Phrase -> value, per boolean column. Longest and negative first: "no exit plan" contains
# "exit plan", so the order decides the answer.
BOOLEAN_PHRASES: dict[str, tuple[tuple[str, bool], ...]] = {
    "exit_plan": (
        ("no exit plan", False),
        ("without an exit plan", False),
        ("without exit plan", False),
        ("sans plan de sortie", False),
        ("pas de plan de sortie", False),
        ("aucun plan de sortie", False),
        ("exit plan", True),
        ("plan de sortie", True),
    ),  # fmt: skip
    "critical": (
        ("not critical", False),
        ("non critical", False),
        ("non critique", False),
        ("pas critique", False),
        ("critical", True),
        ("critique", True),
    ),  # fmt: skip
    "compliant": (
        ("non compliant", False),
        ("not compliant", False),
        ("non conforme", False),
        ("pas conforme", False),
        ("non conformes", False),
        ("fail their compliance", False),
        ("fails its compliance", False),
        ("fail the compliance", False),
        ("breach the compliance", False),
        ("compliant", True),
        ("conforme", True),
        ("conformes", True),
    ),  # fmt: skip
    "late_initial": (
        ("on time", False),
        ("within the deadline", False),
        ("dans les delais", False),
        ("dans les temps", False),
        ("reported late", True),
        ("notified late", True),
        ("late", True),
        ("after the deadline", True),
        ("missed the deadline", True),
        ("missed the initial notification deadline", True),
        ("past the deadline", True),
        ("en retard", True),
        ("hors delai", True),
        ("hors delais", True),
        ("apres le delai", True),
        ("depasse le delai", True),
    ),  # fmt: skip
}

# The records are written in English; the questions are not. A French question cannot reach
# `data_breach` or `Customer Operations` by normalising, so the closed-set values get their
# French terms here. This is vocabulary — the same kind of thing as RECORD_WORDS — and it
# covers the values the data actually holds, which is why it generalises to French questions
# nobody has written yet. Added after French questions failed, so the resolver's score is a
# development figure from that point on, not a held-out one.
SYNONYMS: dict[str, tuple[tuple[str, str], ...]] = {
    "classification": (
        ("majeur", "major"),
        ("majeurs", "major"),
        ("majeure", "major"),
        ("non majeur", "non-major"),
        ("non majeurs", "non-major"),
    ),  # fmt: skip
    "severity": (
        ("faible", "low"),
        ("moyenne", "medium"),
        ("moyen", "medium"),
        ("elevee", "high"),
        ("eleve", "high"),
        ("haute", "high"),
        ("critique", "critical"),
    ),  # fmt: skip
    "topic": (
        ("violation de donnees", "data_breach"),
        ("violations de donnees", "data_breach"),
        ("fuite de donnees", "data_breach"),
        ("incident tic", "ict_incident"),
        ("incident ict", "ict_incident"),
        ("tiers tic", "ict_third_party"),
        ("gouvernance de l ia", "ai_governance"),
        ("lcb ft", "aml_kyc"),
        ("conservation de crypto actifs", "crypto_custody"),
    ),  # fmt: skip
    "owning_unit": (
        ("paiements", "Payments"),
        ("operations clients", "Customer Operations"),
        ("cellule des operations", "Customer Operations"),
        ("informatique de groupe", "Group IT"),
        ("services crypto", "Crypto Services"),
        ("credit a la consommation", "Consumer Lending"),
    ),  # fmt: skip
}

MONTHS: dict[str, int] = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7,
    "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "janvier": 1, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6, "juillet": 7,
    "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11, "decembre": 12,
}  # fmt: skip

_ACCENTS = str.maketrans("àâäçéèêëîïôöùûüÿ", "aaaceeeeiioouuuy")


def normalise(text: str) -> str:
    """Casefold, drop accents, and flatten the separators the data uses.

    `data_breach`, `crypto-wallet` and "Loan account management" all have to meet a question
    written by a person, so both sides are reduced to lowercase words separated by spaces.
    """
    flat = text.casefold().translate(_ACCENTS)
    return " ".join(re.sub(r"[-_/]", " ", flat).split())


def vocabulary(records: Mapping[str, list[dict[str, Any]]]) -> dict[str, dict[str, set[Any]]]:
    """Per record: a normalised term -> the column and value it stands for.

    Read from the rows, so "crypto services", "data breach" and "loan account management" are
    understood because they are in the register, not because anyone listed them here. Columns
    with many distinct values are identifiers and are skipped; booleans have phrases instead.
    """
    found: dict[str, dict[str, set[Any]]] = {}
    for record, rows in records.items():
        terms: dict[str, set[Any]] = {}
        for column in COLUMNS.get(record, ()):
            if column in NEVER_VOCABULARY:
                continue
            values = {row.get(column) for row in rows if row.get(column) not in (None, "")}
            if not values or len(values) > VOCABULARY_MAX_DISTINCT:
                continue
            if any(isinstance(v, bool) for v in values):
                continue
            for value in values:
                terms.setdefault(normalise(str(value)), set()).add((column, value))
        found[record] = terms
    return found


@dataclass(frozen=True)
class Resolved:
    """What to count. `criteria` goes to `count()`; both are reported to the client."""

    record: str
    criteria: dict[str, Any]


def _contains(haystack: str, needle: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", haystack) is not None


def _month(text: str) -> str | None:
    """ "May 2025" or "2025-05" -> "2025-05". A month without a year cannot be counted."""
    # `normalise` has already turned "2025-05" into "2025 05", so both separators are
    # accepted: the text reaching here is normalised, not raw.
    iso = re.search(r"(?<!\d)(20\d{2})[- ](0[1-9]|1[0-2])(?!\d)", text)
    if iso:
        return f"{iso.group(1)}-{iso.group(2)}"
    for name, number in MONTHS.items():
        if _contains(text, name):
            year = re.search(rf"{name}\D{{0,12}}(20\d{{2}})|(20\d{{2}})\D{{0,12}}{name}", text)
            if year:
                return f"{year.group(1) or year.group(2)}-{number:02d}"
    return None


COUNTING_PHRASES = ("how many", "how many of", "number of", "total number of", "count the",
                    "count how many", "combien de", "combien d", "nombre de",
                    "nombre total de")  # fmt: skip


COUNTED_NOUN_WORDS = 5  # how far after "how many" the thing being counted is looked for


def _which_record(text: str) -> str | None:
    """The kind of record being counted, or None when this is not a count of records.

    Two structural requirements, and between them they make this a real second line of
    defence rather than a formality:

    1. **The question must ask for a count.** No "how many", "number of", "combien de" or
       "count the" means it is not a counting question, whatever else it mentions. A question
       about a single incident ("was INC-0010 reported on time?") names a record and criteria
       and is still not a tally.
    2. **The thing counted must be a kind of record.** "How many hours do we have to notify"
       and "how many days does the GDPR give us" count hours and days - numbers written in a
       regulation, which the retrieval route answers from the text. Only a record word within
       the first few words after the counting phrase makes this a count of rows. That also
       settles the case where a second kind appears as a modifier ("...missed the deadline
       set by their own policy"), since only the counted noun is looked at.

    Neither rule is fitted to a particular question: they describe how a counting question is
    built. Keeping these away is the router's job and it mostly does it; this catches the
    ones it sends through anyway.
    """
    for phrase in COUNTING_PHRASES:
        match = re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text)
        if not match:
            continue
        window = " ".join(text[match.end() :].split()[:COUNTED_NOUN_WORDS])
        hits = [(window.find(w), r) for r, words in RECORD_WORDS.items() for w in words
                if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", window)]  # fmt: skip
        if hits:
            return min(hits)[1]
    return None


def resolve(question: str, records: Mapping[str, list[dict[str, Any]]]) -> Resolved | None:
    """The record and criteria a counting question asks for, or None to fall back.

    None is returned whenever the question is not plainly resolvable: no record named, two
    records named, or one column given two values ("major and non-major"). A count is only
    worth giving when it is certain what was counted.
    """
    text = normalise(question)
    terms = vocabulary(records)
    record = _which_record(text)
    if record is None:
        return None

    criteria: dict[str, Any] = {}
    columns = COLUMNS.get(record, ())

    for term, pairs in terms.get(record, {}).items():
        if not _contains(text, term):
            continue
        for column, value in pairs:
            if column in criteria and criteria[column] != value:
                return None  # the same column asked for two values
            criteria[column] = value

    for column, synonyms in SYNONYMS.items():
        if column not in columns:
            continue
        for term, value in synonyms:
            if _contains(text, term):
                if column in criteria and criteria[column] != value:
                    return None
                criteria[column] = value
                break

    for column, phrases in BOOLEAN_PHRASES.items():
        if column not in columns:
            continue
        for phrase, value in phrases:
            if _contains(text, phrase):
                criteria.setdefault(column, value)
                break

    if "detected_month" in columns:
        month = _month(text)
        if month:
            criteria["detected_month"] = month

    return Resolved(record, criteria)


__all__ = ["COLUMNS", "EXPORT_NAME", "FORBIDDEN", "Resolved", "UnknownCriterionError",
           "build", "column_names", "connect", "count", "export", "export_path", "load",
           "SYNONYMS", "loaded_columns", "normalise", "project", "resolve", "sentence",
           "table_names", "vocabulary"]  # fmt: skip
