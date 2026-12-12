"""Answer correctness measured in code: key facts, citations, verdict prompts, agreement.

Key facts: a fact is found when any of its accepted forms is found in the normalised
answer (normalisation and fact forms: reglens/text_facts.py, shared with the answer
pipeline's grounding check).

Citations: every mention of an act together with an article ("RTS 2025/301, Art. 5",
"l'art. 7(1) EMD2") must match the header of a source cited ([S1]...) in the same
sentence: same act, same article number (paragraphs and points are ignored).
  - A sentence that introduces a list (it ends with ":") is cited by the markers of the
    list items that follow it.
  - A mention in parentheses that the cited source itself contains ("(Delegated Regulation
    (EU) 2024/1772, Articles 1 to 8)" quoted from the cited article) is a quotation, not
    a claim: counted apart, not checked.
  - Bare article numbers without an act are counted apart and not checked: they are
    often references quoted from inside the cited article.

Verdicts: the judge chooses only among the labels of the family of the expected verdict
(compliance, deadline, reportability or yes/no), plus CANNOT_CONCLUDE. The family tells
the judge what kind of question it is, not the expected answer.
"""

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from reglens.evaluation.golden_set import SINGLE_SCOPE, VERDICTS
from reglens.text_facts import (
    ARTICLE,
    MARKER,
    act_near,
    form_found,
    normalise,
    sentences,
    source_articles,
    source_quotes,
)

# ---------- key facts ----------


def facts_found(facts: Sequence[Sequence[str]], answer: str) -> list[bool]:
    """For each fact (a list of accepted forms), whether any form is in the answer."""
    text = normalise(answer)
    return [any(form_found(form, text) for form in forms) for forms in facts]


# ---------- citations ----------


@dataclass
class CitationCheck:
    sentence: str
    act: str  # doc_id of the act named
    article: str
    cited: list[str]  # labels cited in the sentence
    status: str  # "correct", "wrong_source" (cited, but not that article) or "no_citation"


@dataclass
class CitationResult:
    checks: list[CitationCheck]
    bare: int  # article numbers without an act: not checked
    quoted: int  # mentions in parentheses quoted from the cited source: not checked


_LIST_ITEM = re.compile(r"^(?:[-*•]|\d+[.)]|[a-z]\)|[ivx]+\))\s")


def _labels(sentence: str) -> list[str]:
    inside = " ".join(re.findall(r"\[(S\d+[^\]]*)\]", sentence))
    return list(dict.fromkeys(re.findall(r"\bS\d+\b", inside)))


def _in_parentheses(text: str, pos: int) -> bool:
    depth = 0
    for ch in text[:pos]:  # a ")" without its "(" (list markers like "d)") is ignored
        depth = depth + 1 if ch == "(" else max(0, depth - 1) if ch == ")" else depth
    return depth > 0


def check_citations(answer: str, contexts: Sequence[str],
                    aliases: dict[str, str]) -> CitationResult:  # fmt: skip
    """Checks of every act + article mention (see the module docstring)."""
    by_label = source_articles(contexts)
    blocks = {m[1]: b for b in contexts if (m := re.match(r"^\[(S\d+)\]", b))}
    result = CitationResult([], 0, 0)
    parts = sentences(answer)
    for i, sentence in enumerate(parts):
        cited = _labels(sentence)
        if not cited and sentence.rstrip().endswith(":"):  # a list follows: its markers
            for item in parts[i + 1 :]:
                if not _LIST_ITEM.match(item):
                    break
                cited += [label for label in _labels(item) if label not in cited]
        plain = MARKER.sub(lambda m: " " * len(m[0]), sentence)  # keep the offsets
        previous_end = 0
        for m in ARTICLE.finditer(plain):
            act = act_near(plain, m.start(), m.end(), previous_end, aliases)
            previous_end = m.end()
            if act is None:
                result.bare += 1
                continue
            article = m[1]
            if _in_parentheses(plain, m.start()) and any(
                source_quotes(blocks.get(label, ""), act, article, aliases) for label in cited
            ):
                result.quoted += 1
                continue
            if not cited:
                status = "no_citation"
            elif any(by_label.get(label) == (act, article) for label in cited):
                status = "correct"
            else:
                status = "wrong_source"
            result.checks.append(CitationCheck(sentence, act, article, cited, status))
    return result


# ---------- verdict extraction (prompt for the judge) ----------

LABEL_FAMILIES = [("COMPLIANT", "STRICTER", "NOT_COMPLIANT"), ("ON_TIME", "LATE"),
                  ("REPORTABLE", "NOT_REPORTABLE"), ("YES", "NO")]  # fmt: skip
LABEL_HELP = {
    "COMPLIANT": "the policy or provider meets the rule",
    "STRICTER": "the policy meets the rule with a stricter limit than required",
    "NOT_COMPLIANT": "the policy or provider does not meet the rule (more lenient, missing)",
    "ON_TIME": "the incident was notified within the deadline",
    "LATE": "the incident was notified after the deadline",
    "REPORTABLE": "the incident had to be reported",
    "NOT_REPORTABLE": "the incident did not have to be reported",
    "YES": "the answer to the yes-no question is yes",
    "NO": "the answer to the yes-no question is no",
    "CANNOT_CONCLUDE": "the answer says it cannot conclude, or states no conclusion for this scope",
}
assert {label for family in LABEL_FAMILIES for label in family} == set(VERDICTS) - {"REFUSAL"}


def label_family(expected: str) -> list[str]:
    """The labels the judge may choose for a scope whose expected verdict is `expected`."""
    family = next(f for f in LABEL_FAMILIES if expected in f)
    return [*family, "CANNOT_CONCLUDE"]


SCOPE_HELP = {
    "answer": "the main conclusion of the answer",
    "DORA": "the conclusion under DORA and its technical standards",
    "policy": "the conclusion under the unit's own internal policy",
}
VERDICT_PROMPT = """You read an answer written by a compliance assistant. Report the \
conclusion the answer states, whether or not it is right. Do not use your own knowledge.

Labels:
{labels}

Give a one-sentence reason first, then one label for each scope, among the labels listed for \
it:
{scopes}
If the answer gives results for several conditions within a scope, report its overall \
conclusion for that scope.

Question: {question}

Answer:
{answer}"""


def verdict_messages(question: str, answer: str,
                     scopes: dict[str, list[str]]) -> list[dict[str, str]]:  # fmt: skip
    """`scopes`: scope -> the labels allowed for it (see label_family)."""
    used = list(dict.fromkeys(label for labels in scopes.values() for label in labels))
    labels = "\n".join(f"- {label}: {LABEL_HELP[label]}." for label in used)
    lines = "\n".join(f"- {s}: {SCOPE_HELP.get(s, s)} ({', '.join(allowed)})"
                      for s, allowed in scopes.items())  # fmt: skip
    content = VERDICT_PROMPT.format(labels=labels, scopes=lines, question=question,
                                    answer=answer)  # fmt: skip
    return [{"role": "user", "content": content}]


def verdict_schema(scopes: dict[str, list[str]]) -> dict[str, object]:
    """Structured output: the judge's reason, then one allowed label per scope. The reason
    comes first so the model writes it before choosing (it generates fields in order)."""
    properties: dict[str, object] = {"reason": {"type": "string"}}
    properties.update({s: {"type": "string", "enum": allowed} for s, allowed in scopes.items()})
    return {"type": "json_schema", "json_schema": {"name": "verdict", "strict": True, "schema": {
        "type": "object", "properties": properties,
        "required": ["reason", *scopes], "additionalProperties": False,
    }}}  # fmt: skip


# ---------- answer correctness against the reference answer (prompt for the judge) ----------

POINT_STATUS = ["covered", "contradicted", "missing"]
CORRECTNESS_PROMPT = """You check whether an answer states the key points of a reference \
answer to the same question.

For each numbered reference point, give a one-sentence reason first, then decide:
- covered: the answer states it, in any words or language;
- contradicted: the answer states something incompatible with it;
- missing: the answer does not state it.
A point only partly stated (for example 2 of 3 listed measures) counts as missing.
Extra information in the answer (more details, article references, other sources) is \
neither good nor bad here: judge only the reference points. Do not use your own knowledge.

Question: {question}

Reference points:
{points}

Answer:
{answer}"""


def _hash(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()[:12]


# Recorded with every result, so a score always names the judge prompt that produced it.
VERDICT_PROMPT_HASH = _hash(VERDICT_PROMPT, LABEL_HELP, SCOPE_HELP, LABEL_FAMILIES)
CORRECTNESS_PROMPT_HASH = _hash(CORRECTNESS_PROMPT, POINT_STATUS)


def correctness_messages(question: str, points: Sequence[str],
                         answer: str) -> list[dict[str, str]]:  # fmt: skip
    """`points`: the question's fixed reference points (one fact each), numbered from 1."""
    numbered = "\n".join(f"{i}. {p}" for i, p in enumerate(points, 1))
    content = CORRECTNESS_PROMPT.format(question=question, points=numbered, answer=answer)
    return [{"role": "user", "content": content}]


def correctness_schema(n_points: int) -> dict[str, object]:
    """One item per reference point: its number, the reason, then the status."""
    point = {"type": "object", "required": ["number", "reason", "status"],
             "additionalProperties": False,
             "properties": {"number": {"type": "integer", "enum": list(range(1, n_points + 1))},
                            "reason": {"type": "string"},
                            "status": {"type": "string", "enum": POINT_STATUS}}}  # fmt: skip
    return {"type": "json_schema", "json_schema": {"name": "correctness", "strict": True,
            "schema": {"type": "object", "required": ["points"], "additionalProperties": False,
                       "properties": {"points": {"type": "array", "items": point,
                                                 "minItems": n_points,
                                                 "maxItems": n_points}}}}}  # fmt: skip


def correctness_score(points: Sequence[dict[str, Any]],
                      n_points: int) -> tuple[bool, float | None]:  # fmt: skip
    """(correct: every point covered and none contradicted, share of points covered).
    (False, None) when the reply does not judge each of the `n_points` points exactly once."""
    if sorted(p.get("number", 0) for p in points) != list(range(1, n_points + 1)):
        return False, None
    covered = sum(p["status"] == "covered" for p in points)
    return covered == n_points, round(covered / n_points, 3)


# ---------- agreement ----------

# Faithfulness counts as "faithful" for the agreement with the labels from this score;
# fixed before any label existed.
FAITHFUL_THRESHOLD = 0.8


def labels_file(split: str) -> str:
    """The human-label sheet of a split, in data/golden_set/."""
    return f"human_labels_{split}.csv"


LABELS_FILE = labels_file("dev")


def parse_human_verdict(text: str) -> dict[str, str]:
    """'NO' -> {answer: NO}; 'DORA=ON_TIME; policy=LATE' -> {DORA: ON_TIME, policy: LATE}."""
    text = text.strip()
    if "=" not in text:
        return {SINGLE_SCOPE: text.upper()} if text else {}
    pairs = (part.split("=", 1) for part in text.split(";") if part.strip())
    return {scope.strip(): label.strip().upper() for scope, label in pairs}


def agreement(human: Sequence[str], judge: Sequence[str]) -> dict[str, object]:
    """Raw agreement and Cohen's kappa of two label lists over the same items."""
    agree = sum(h == j for h, j in zip(human, judge, strict=True))
    kappa = cohen_kappa(human, judge)
    return {"n": len(human), "agree": agree, "counts": f"{agree}/{len(human)}",
            "raw": round(agree / len(human), 3),
            "kappa": None if kappa is None else round(kappa, 3)}  # fmt: skip


def cohen_kappa(a: Sequence[str], b: Sequence[str]) -> float | None:
    """Cohen's kappa of two raters over the same items (None if undefined: one label only)."""
    if len(a) != len(b) or not a:
        raise ValueError("two non-empty label lists of the same length are needed")
    n = len(a)
    observed = sum(x == y for x, y in zip(a, b, strict=True)) / n
    labels = set(a) | set(b)
    expected = sum((list(a).count(k) / n) * (list(b).count(k) / n) for k in labels)
    if expected == 1:
        return None
    return (observed - expected) / (1 - expected)
