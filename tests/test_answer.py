"""Answer helpers without the LLM or Qdrant: refusal, source selection, labels, budget."""

import asyncio
from typing import Any
from unittest.mock import MagicMock

from reglens.generation import answer as ans
from reglens.retrieval.search import Hit


def hit(parent: str, score: float = 0.9, *, text: str = "chunk text", langue: str = "en",
        type_doc: str = "regulations", reglement: str | None = "DORA") -> Hit:  # fmt: skip
    doc = parent.split("#")[0]
    return Hit(f"{parent}/{langue}", score, {
        "parent_id": parent, "doc_id": doc, "text": text, "langue": langue,
        "type_doc": type_doc, "reglement": reglement,
    })  # fmt: skip


def policy(parent: str, score: float = 0.9) -> Hit:
    return hit(parent, score, type_doc="policies", reglement=None)


def test_below_the_threshold_the_answer_is_refused_without_calling_the_llm() -> None:
    llm: Any = MagicMock()
    result = asyncio.run(ans.answer(
        "q", "fr", [hit("dora#art-19", 0.1)], threshold=0.3, llm=llm, model="m",
        providers=["mistral"], temperature=0.0, max_tokens=10, qdrant=MagicMock(),
        collection="c", budget=1500, count=len,
    ))  # fmt: skip
    assert result.refused and result.refused_by == "threshold"
    assert result.text == ans.REFUSAL["fr"]
    llm.chat.assert_not_called()


def test_selection_keeps_at_most_two_sources_per_document() -> None:
    hits = [policy("POL-051#s3"), policy("POL-051#s1"), policy("POL-051#s0"),
            policy("POL-052#s3"), hit("psd2_rts_sca#art-4"), policy("POL-053#s3")]  # fmt: skip
    chosen = [h.parent_id for h in ans.select_hits(hits, n=5, per_doc=2)]
    assert chosen == ["POL-051#s3", "POL-051#s1", "POL-052#s3", "psd2_rts_sca#art-4",
                      "POL-053#s3"]  # fmt: skip


def test_selection_brings_in_a_regulation_when_the_top_has_none() -> None:
    hits = [policy(f"POL-0{i}#s3") for i in range(10, 17)] + [hit("dora#art-28", 0.2)]
    chosen = ans.select_hits(hits, n=5, per_doc=2)
    assert len(chosen) == 5 and chosen[-1].parent_id == "dora#art-28"
    assert [h.parent_id for h in chosen[:4]] == [f"POL-0{i}#s3" for i in range(10, 14)]


def test_selection_skips_the_same_parent_twice_in_one_language() -> None:
    hits = [hit("dora#art-19"), hit("dora#art-19"), hit("dora#art-19", langue="fr")]
    chosen = ans.select_hits(hits, n=5, per_doc=5)
    assert [(h.parent_id, h.payload["langue"]) for h in chosen] == [
        ("dora#art-19", "en"), ("dora#art-19", "fr")]  # fmt: skip


def test_labels_name_the_act_article_policy_section_incident_and_provider() -> None:
    assert ans.title(hit("psd2_rts_sca#art-4", reglement="RTS 2018/389"), "") == \
        "RTS 2018/389, Art. 4"  # fmt: skip
    assert ans.title(hit("dora#anx-I"), "") == "DORA, Annex I"
    assert ans.title(policy("POL-005#s3"), "3. Reporting of major incidents\nWhen...") == \
        "POL-005 — 3. Reporting of major incidents"  # fmt: skip
    assert ans.title(hit("incident_log#INC-0010", type_doc="logs"), "") == \
        "Incident log — INC-0010"  # fmt: skip
    assert ans.title(hit("register#PRV-003", type_doc="register"), "") == \
        "ICT provider register — PRV-003"  # fmt: skip


def test_the_user_message_follows_the_template() -> None:
    sources = [ans.Source("S1", "dora", "dora#art-19", "en", "DORA, Art. 19", "Text.")]
    system, user = ans.messages("When?", "en", sources)
    assert ans.REFUSAL["en"] in system["content"]
    assert user["content"] == "Sources:\n[S1] DORA, Art. 19 (dora, en)\nText.\nQuestion: When?"


def test_only_existing_source_labels_become_citations() -> None:
    sources = [ans.Source("S1", "dora", "dora#art-19", "en", "DORA, Art. 19", "t"),
               ans.Source("S2", "dora", "dora#art-28", "en", "DORA, Art. 28", "t")]  # fmt: skip
    text = "Report within 4 hours [S1]. Exit plans are required [S2][S1]. Other [S9]."
    assert ans.cited_parents(text, sources) == ["dora#art-19", "dora#art-28"]
    assert ans.cited_parents("Rule [S2, Art. 28(8)] and [S1, S2].", sources) == \
        ["dora#art-28", "dora#art-19"]  # fmt: skip


def test_a_model_refusal_is_the_refusal_sentence_alone_in_either_language() -> None:
    assert ans.is_refusal("The corpus does not allow a conclusion on this question.")
    assert ans.is_refusal("  Le corpus ne permet pas de conclure sur cette question.\n")
    assert not ans.is_refusal("DORA requires a notification within 4 hours [S1].")


def test_a_partial_answer_containing_the_refusal_sentence_is_an_answer() -> None:
    text = ("La notification a été envoyée le 2025-11-24 [S2].\nConclusion : Le corpus ne "
            "permet pas de conclure sur cette question.")  # fmt: skip
    assert not ans.is_refusal(text)


def test_the_judge_context_is_the_source_block_the_generator_reads() -> None:
    source = ans.Source("S1", "dora", "dora#art-19", "en", "DORA, Art. 19", "Text.")
    _, user = ans.messages("When?", "en", [source])
    assert ans.source_block(source) == "[S1] DORA, Art. 19 (dora, en)\nText."
    assert ans.source_block(source) in user["content"]


def incident(parent: str, score: float = 0.5) -> Hit:
    return hit(parent, score, type_doc="logs", reglement=None)


def test_a_pinned_incident_gets_a_source_place_even_when_ranked_low() -> None:
    hits = [policy("POL-001#s3"), policy("POL-002#s3"), hit("dora#art-19"),
            policy("POL-003#s3"), policy("POL-004#s3"), policy("POL-006#s3"),
            incident("incident_log#INC-0001")]  # fmt: skip
    forced = ans.pinned_hits(hits, "Was INC-0001 reported on time?")
    assert [h.parent_id for h in forced] == ["incident_log#INC-0001"]
    chosen = [h.parent_id for h in ans.select_hits(hits, n=5, per_doc=2, forced=forced)]
    # rank order kept; the pinned incident replaces the 5th pick; the regulation stays
    assert chosen == ["POL-001#s3", "POL-002#s3", "dora#art-19", "POL-003#s3",
                      "incident_log#INC-0001"]  # fmt: skip


def test_the_regulation_replaces_a_pick_that_is_not_pinned() -> None:
    hits = [incident("incident_log#INC-0001"), policy("POL-001#s3"), policy("POL-002#s3"),
            policy("POL-003#s3"), policy("POL-004#s3"), hit("dora#art-19", 0.2)]  # fmt: skip
    forced = ans.pinned_hits(hits, "INC-0001")
    chosen = [h.parent_id for h in ans.select_hits(hits, n=5, per_doc=2, forced=forced)]
    assert chosen == ["incident_log#INC-0001", "POL-001#s3", "POL-002#s3", "POL-003#s3",
                      "dora#art-19"]  # fmt: skip


def test_a_pinned_policy_uses_its_best_ranked_section() -> None:
    hits = [hit("dora#art-19"), policy("POL-005#s3"), policy("POL-005#s1")]
    assert [h.parent_id for h in ans.pinned_hits(hits, "Does POL-005 comply?")] == \
        ["POL-005#s3"]  # fmt: skip
    assert ans.pinned_hits(hits, "No id here") == []


def test_without_pinned_ids_the_selection_is_unchanged() -> None:
    hits = [policy("POL-051#s3"), policy("POL-051#s1"), policy("POL-051#s0"),
            policy("POL-052#s3"), hit("psd2_rts_sca#art-4"), policy("POL-053#s3")]  # fmt: skip
    assert ans.select_hits(hits, 5, 2, forced=[]) == ans.select_hits(hits, 5, 2)


def test_parents_that_do_not_fit_the_budget_fall_back_to_the_hit(monkeypatch: Any) -> None:
    parents = {"dora#art-19": "x" * 100, "dora#art-28": "y" * 1000}
    monkeypatch.setattr(ans, "parent_body", lambda client, coll, pid, lang: (None, parents[pid]))
    hits = [hit("dora#art-19"), hit("dora#art-28", text="short")]
    sources = ans.build_sources(hits, MagicMock(), "c", budget=200, count=len)
    assert [s.text for s in sources] == ["x" * 100, "short"]  # whole parent, then hit alone
