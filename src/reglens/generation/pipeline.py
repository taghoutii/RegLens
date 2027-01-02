"""The answer pipeline as one call, from the settings: everything before the LLM call.

Shared by the evaluation scripts and the API, so both run exactly the same retrieval,
source choice and parent expansion. The LLM call and the grounding check follow with
`answer.complete(prepared, llm, guard_aliases(settings.sources_file))`.
"""

import functools
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from reglens.config import Settings
from reglens.corpus.sources import load_corpus
from reglens.generation.answer import IncidentLinks, Prepared, citation_acts, prepare
from reglens.ingestion.embedding import SparseVector
from reglens.retrieval.retriever import Retrieval, Retriever
from reglens.text_facts import act_aliases


class Asked(Protocol):
    """A question and its language ("en" or "fr"): a golden-set question or a request."""

    @property
    def question(self) -> str: ...

    @property
    def language(self) -> str: ...


def incident_links(settings: Settings) -> IncidentLinks:
    s = settings
    return IncidentLinks(s.incident_rule_major, s.incident_rule_non_major,
                         s.incident_policy_topic, s.incident_policy_section)  # fmt: skip


@functools.cache
def follow_acts(sources_file: Path) -> dict[str, str]:
    """Reference key -> doc_id, for citation following (read once)."""
    return citation_acts(load_corpus(sources_file))


@functools.cache
def guard_aliases(sources_file: Path) -> dict[str, str]:
    """Act name -> doc_id, for the grounding check (read once)."""
    return act_aliases(load_corpus(sources_file))


def prepare_question(
    q: Asked,
    retriever: Retriever,
    settings: Settings,
    *,
    search: str | None = None,
    history: Sequence[tuple[str, str]] = (),
    vectors: tuple[list[float], SparseVector] | None = None,
) -> tuple[Retrieval, Prepared]:
    """(search result, prepared answer): everything before the LLM call.

    `search` replaces the question for retrieval and source choice only (the API passes a
    follow-up rewritten to stand on its own: results/EXPERIMENTS.md, "Follow-up
    questions"); the prompt always gets the question as the person asked it, with
    `history` as earlier turns. Both default to the question alone, so every evaluation
    script runs exactly the pipeline it ran before.
    """
    text = search or q.question
    found = retriever.search(text, mode="hybrid", k=settings.search_candidates,
                             rerank=True, vectors=vectors)  # fmt: skip
    acts = follow_acts(settings.sources_file) if settings.follow_citations else None
    prepared = prepare(
        q.question, q.language, found.hits, history=history, search=search,
        model=settings.generator_model, providers=settings.generator_providers,
        temperature=settings.llm_temperature, max_tokens=settings.generator_max_tokens,
        qdrant=retriever.client, collection=retriever.collection,
        budget=settings.context_budget_tokens,
        count=lambda text: retriever.encoder.count([text])[0],
        n_sources=settings.answer_top_k, per_doc=settings.answer_max_per_doc,
        links=incident_links(settings), acts=acts, vector=found.vector,
    )  # fmt: skip
    return found, prepared
