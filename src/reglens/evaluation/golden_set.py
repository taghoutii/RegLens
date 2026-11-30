"""The golden set: evaluation questions with their expected evidence.

Evidence items are parent units (`doc_id`, `parent_id`), so they stay valid when the
chunking changes. `validate` checks every item against the chunks on disk.
"""

from collections.abc import Iterable
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict

from reglens.corpus.sources import Language

Category = Literal["factual", "multi_hop", "register", "policy_compliance", "logs",
                   "out_of_corpus"]  # fmt: skip


class EvidenceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    doc_id: str
    parent_id: str


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    category: Category
    language: Language
    question: str
    evidence: list[EvidenceItem]
    reference_answer: str
    answer_source: Literal["manual", "ground_truth", "ragas"]
    split: Literal["dev", "test"] = "dev"


def load(path: Path) -> list[Question]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [Question.model_validate(q) for q in raw["questions"]]


def validate(questions: list[Question], known: Iterable[tuple[str, str]]) -> list[str]:
    """Problems found (empty when valid): unknown evidence, duplicate ids, evidence on an
    out-of-corpus question or none on another."""
    known_set = set(known)
    problems = []
    ids = [q.id for q in questions]
    problems += [f"duplicate id {i}" for i in sorted({i for i in ids if ids.count(i) > 1})]
    for q in questions:
        if q.category == "out_of_corpus" and q.evidence:
            problems.append(f"{q.id}: out-of-corpus question with evidence")
        if q.category != "out_of_corpus" and not q.evidence:
            problems.append(f"{q.id}: no evidence")
        for e in q.evidence:
            if (e.doc_id, e.parent_id) not in known_set:
                problems.append(f"{q.id}: unknown evidence {e.doc_id} / {e.parent_id}")
    return problems
