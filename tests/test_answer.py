"""Answer helpers without the LLM or Qdrant: refusal, source selection, labels, budget."""

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from reglens.corpus.sources import Corpus
from reglens.generation import answer as ans
from reglens.generation.openrouter import OpenRouterClient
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


def test_a_low_reranker_score_still_goes_to_the_generator_which_decides_the_refusal(
        monkeypatch: Any) -> None:  # fmt: skip
    monkeypatch.setattr(ans, "parent_chunks",
                        lambda client, coll, pid, lang: (None, [(0, pid)]))  # fmt: skip
    llm: Any = MagicMock()
    llm.chat = AsyncMock(return_value=MagicMock(text=ans.REFUSAL["fr"]))
    result = asyncio.run(ans.answer(
        "q", "fr", [hit("dora#art-19", 0.001)], llm=llm, model="m",
        providers=["mistral"], temperature=0.0, max_tokens=10, qdrant=MagicMock(),
        collection="c", budget=1500, count=len,
    ))  # fmt: skip
    llm.chat.assert_called_once()
    assert result.refused and result.text == ans.REFUSAL["fr"]
    assert [s.parent_id for s in result.sources] == ["dora#art-19"]
    # an answer is not a refusal, whatever the score
    llm.chat = AsyncMock(return_value=MagicMock(text="DORA requires it [S1]."))
    answered = asyncio.run(ans.answer(
        "q", "fr", [hit("dora#art-19", 0.001)], llm=llm, model="m",
        providers=["mistral"], temperature=0.0, max_tokens=10, qdrant=MagicMock(),
        collection="c", budget=1500, count=len,
    ))  # fmt: skip
    assert not answered.refused and answered.cited == ["dora#art-19"]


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


def test_the_overlap_repeated_at_the_start_of_a_chunk_is_kept_once() -> None:
    a = "Article 27\nPoint f) changes since the previous review;"
    b = "changes since the previous review;\ng) a summary of the findings;"
    c = "Unrelated start of a chunk with no overlap at all."
    assert ans.strip_overlap([a, b, c]) == [a, "g) a summary of the findings;", c]
    assert ans.strip_overlap(["ab", "ab"]) == ["ab", "ab"]  # too short to be an overlap


def test_parents_that_do_not_fit_become_a_window_of_chunks_marked_as_excerpt(
        monkeypatch: Any) -> None:  # fmt: skip
    parents = {
        "dora#art-19": (None, [(0, "x" * 100)]),
        "dora#art-28": ("ctx", [(0, "a" * 40), (1, "b" * 40), (2, "c" * 40), (3, "d" * 40)]),
    }  # fmt: skip
    monkeypatch.setattr(ans, "parent_chunks", lambda client, coll, pid, lang: parents[pid])
    big = hit("dora#art-28")
    big.payload["position"] = 2
    sources = ans.build_sources([hit("dora#art-19"), big], MagicMock(), "c", budget=230,
                                count=len)  # fmt: skip
    assert [s.text for s in sources] == [
        "x" * 100,
        # 130 tokens left: the hit's chunk (2), then its next (3) and previous (1) neighbours
        "ctx\n" + "\n".join(["b" * 40, "c" * 40, "d" * 40]),
    ]  # fmt: skip
    assert sources[0].title == "DORA, Art. 19"
    assert sources[1].title == "DORA, Art. 28 (excerpt)"


def test_a_long_first_article_does_not_push_out_a_pinned_incident(monkeypatch: Any) -> None:
    parents = {
        "dora#art-19": (None, [(0, "0" * 100), (1, "1" * 100)]),  # whole parent: 201
        "incident_log#INC-0185": (None, [(0, "i" * 80)]),
    }  # fmt: skip
    monkeypatch.setattr(ans, "parent_chunks", lambda client, coll, pid, lang: parents[pid])
    article = hit("dora#art-19")
    article.payload["position"] = 1
    incident = hit("incident_log#INC-0185", type_doc="logs", reglement=None)
    hits = [article, incident]
    # Not forced: the whole article (201) is taken first and the incident (80) no longer fits.
    plain = ans.build_sources(hits, MagicMock(), "c", budget=250, count=len)
    assert [s.parent_id for s in plain] == ["dora#art-19"]
    # Forced: the incident's 80 tokens are reserved, so the article becomes its chunk.
    sources = ans.build_sources(hits, MagicMock(), "c", budget=250, count=len,
                                forced=[incident])  # fmt: skip
    assert [s.parent_id for s in sources] == ["dora#art-19", "incident_log#INC-0185"]
    assert sources[0].text == "1" * 100 and sources[0].title == "DORA, Art. 19 (excerpt)"
    assert sources[1].text == "i" * 80 and sources[1].title == "Incident log — INC-0185"


def test_the_top_source_stays_whole_when_it_fits(monkeypatch: Any) -> None:
    parents = {
        "dora#art-19": (None, [(0, "a" * 100), (1, "b" * 100)]),  # whole: 201
        "dora#art-28": (None, [(i, str(i) * 60) for i in range(5)]),  # whole: 304
        "dora#art-30": (None, [(0, "c" * 40)]),
    }  # fmt: skip
    monkeypatch.setattr(ans, "parent_chunks", lambda client, coll, pid, lang: parents[pid])
    second = hit("dora#art-28")
    second.payload["position"] = 2
    sources = ans.build_sources([hit("dora#art-19"), second, hit("dora#art-30")], MagicMock(),
                                "c", budget=400, count=len)  # fmt: skip
    # pass 1: the top article whole (201), the 2nd its chunk (60), the 3rd whole (40);
    # pass 2: 99 tokens left grow only the excerpt: one more chunk (60 + 1)
    assert sources[0].text == "a" * 100 + "\n" + "b" * 100
    assert sources[0].title == "DORA, Art. 19"
    assert sources[1].text == "2" * 60 + "\n" + "3" * 60
    assert sources[1].title == "DORA, Art. 28 (excerpt)"
    assert sources[2].text == "c" * 40


def test_forced_sources_are_the_pinned_ones_and_the_first_regulation() -> None:
    incident = hit("incident_log#INC-0185", type_doc="logs", reglement=None)
    chosen = [policy("POL-001#s3"), incident, hit("dora#art-19"), hit("dora#art-20")]
    assert [h.parent_id for h in ans.forced_hits(chosen, [incident])] == [
        "incident_log#INC-0185", "dora#art-19"]  # fmt: skip


def test_a_source_whose_hit_chunk_alone_does_not_fit_is_left_out(monkeypatch: Any) -> None:
    monkeypatch.setattr(ans, "parent_chunks",
                        lambda client, coll, pid, lang: (None, [(0, "y" * 500)]))  # fmt: skip
    assert ans.build_sources([hit("dora#art-28")], MagicMock(), "c", budget=200,
                             count=len) == []  # fmt: skip


SETTINGS: dict[str, Any] = {"model": "m", "providers": ["mistral"], "temperature": 0.0,
                            "max_tokens": 10}  # fmt: skip


def test_a_request_rebuilt_from_stored_source_blocks_has_the_same_key(monkeypatch: Any) -> None:
    monkeypatch.setattr(ans, "parent_chunks",
                        lambda client, coll, pid, lang: (None, [(0, f"about {pid}")]))  # fmt: skip
    p = ans.prepare("q?", "en", [hit("dora#art-19"), policy("POL-005#s3")],
                    qdrant=MagicMock(), collection="c", budget=1000, count=len,
                    **SETTINGS)  # fmt: skip
    rebuilt = ans.generator_body("q?", "en", [ans.source_block(s) for s in p.sources], **SETTINGS)
    assert OpenRouterClient.request_key(rebuilt) == OpenRouterClient.request_key(p.body)
    # any change to a source block changes the key
    changed = ans.generator_body("q?", "en", [ans.source_block(s) + " " for s in p.sources],
                                 **SETTINGS)  # fmt: skip
    assert OpenRouterClient.request_key(changed) != OpenRouterClient.request_key(p.body)


class FakeQdrant:
    """scroll() over in-memory payloads, with exact-match `must` conditions only."""

    def __init__(self, payloads: list[dict[str, Any]]) -> None:
        self.points = [MagicMock(id=f"p{i}", payload=p) for i, p in enumerate(payloads)]

    def scroll(self, collection: str, scroll_filter: Any, **_: Any) -> tuple[list[Any], None]:
        must = scroll_filter.must or []
        return [p for p in self.points
                if all(p.payload.get(c.key) == c.match.value for c in must)], None  # fmt: skip


LINKS = ans.IncidentLinks("dora_rts_incident_reporting#art-5", "dora#art-19", "ict_incident", 3)


def payload(parent: str, langue: str, type_doc: str, **extra: Any) -> dict[str, Any]:
    return {"parent_id": parent, "doc_id": parent.split("#")[0], "langue": langue,
            "type_doc": type_doc, "position": 0, "text": parent, **extra}  # fmt: skip


def corpus() -> Any:  # a FakeQdrant, passed where a QdrantClient is expected
    return FakeQdrant([
        payload("dora_rts_incident_reporting#art-5", "en", "regulations", reglement="RTS"),
        payload("dora_rts_incident_reporting#art-5", "fr", "regulations", reglement="RTS"),
        payload("dora#art-19", "en", "regulations", reglement="DORA"),
        payload("POL-005#s2", "en", "policies", unit="BU-OPS", topic="ict_incident"),
        payload("POL-005#s3", "en", "policies", unit="BU-OPS", topic="ict_incident"),
        payload("POL-001#s3", "en", "policies", unit="BU-PAY", topic="ict_incident"),
        payload("POL-055#s3", "en", "policies", unit="BU-OPS", topic="payment_security"),
    ])  # fmt: skip


def linked_incident(classification: str) -> Hit:
    return Hit("inc", 0.5, payload("incident_log#INC-0010", "en", "logs", unit="BU-OPS",
                                   classification=classification))  # fmt: skip


def test_a_major_incident_links_its_rule_and_its_units_reporting_section() -> None:
    linked = ans.linked_hits(corpus(), "c", linked_incident("major"), "fr", LINKS)
    assert [(h.parent_id, h.payload["langue"]) for h in linked] == [
        ("dora_rts_incident_reporting#art-5", "fr"),  # the question's language
        ("POL-005#s3", "en"),  # only in English: the other language
    ]  # fmt: skip


def test_a_non_major_incident_links_the_rule_on_which_incidents_are_reported() -> None:
    linked = ans.linked_hits(corpus(), "c", linked_incident("non-major"), "en", LINKS)
    assert [h.parent_id for h in linked] == ["dora#art-19", "POL-005#s3"]


def test_other_records_of_a_type_named_by_id_are_left_out() -> None:
    hits = [
        incident("incident_log#INC-0085"),
        incident("incident_log#INC-0185"),
        hit("dora#art-19"),
        hit("register#PRV-001", type_doc="register", reglement=None),
    ]
    kept = ans.named_records_only(hits, "Was INC-0185 notified on time?")
    assert [h.parent_id for h in kept] == [
        "incident_log#INC-0185",
        "dora#art-19",
        "register#PRV-001",
    ]  # providers are not named
    both = ans.named_records_only(hits, "Compare INC-0085 and INC-0185.")
    assert [h.parent_id for h in both][:2] == ["incident_log#INC-0085", "incident_log#INC-0185"]
    assert ans.named_records_only(hits, "No id here.") == hits


def test_forced_sources_are_budgeted_first_and_listed_in_rank_order(monkeypatch: Any) -> None:
    parents = {
        "dora#art-28": (None, [(0, "a" * 75), (1, "b" * 75)]),  # ranked, whole: 151
        "dora_rts_incident_reporting#art-5": (None, [(0, "r" * 100), (1, "s" * 100)]),  # 201
    }  # fmt: skip
    monkeypatch.setattr(ans, "parent_chunks", lambda client, coll, pid, lang: parents[pid])
    ranked, rule = hit("dora#art-28"), hit("dora_rts_incident_reporting#art-5")
    # Rank first: the ranked article takes its whole text and the rule is cut.
    plain = ans.build_sources([ranked, rule], MagicMock(), "c", budget=300, count=len,
                              forced=[rule])  # fmt: skip
    assert [s.title.endswith("(excerpt)") for s in plain] == [False, True]
    # Forced first: the rule is whole; the ranked article becomes its chunk; S1 keeps the rank.
    sources = ans.build_sources([ranked, rule], MagicMock(), "c", budget=300, count=len,
                                forced=[rule], first=[rule])  # fmt: skip
    assert [s.parent_id for s in sources] == ["dora#art-28", "dora_rts_incident_reporting#art-5"]
    assert sources[1].text == "r" * 100 + "\n" + "s" * 100
    assert sources[0].text == "a" * 75 and sources[0].title.endswith("(excerpt)")


def test_linked_sources_are_forced_into_the_answer_sources(monkeypatch: Any) -> None:
    monkeypatch.setattr(ans, "parent_chunks",
                        lambda client, coll, pid, lang: (None, [(0, pid)]))  # fmt: skip
    hits = [policy(f"POL-0{i}#s1") for i in range(10, 16)] + [linked_incident("major")]
    sources = ans.choose_sources("Was INC-0010 reported on time?", "en", hits, qdrant=corpus(),
                                 collection="c", budget=1000, count=len, links=LINKS)  # fmt: skip
    parents = [s.parent_id for s in sources]
    assert len(parents) == 5
    assert {"incident_log#INC-0010", "dora_rts_incident_reporting#art-5",
            "POL-005#s3"} <= set(parents)  # fmt: skip
    # without link following, only the pinned incident is forced
    plain = ans.choose_sources("Was INC-0010 reported on time?", "en", hits, qdrant=corpus(),
                               collection="c", budget=1000, count=len)  # fmt: skip
    assert "POL-005#s3" not in [s.parent_id for s in plain]


ACTS = {"PSD2": "psd2", "RTS2018/389": "psd2_rts_sca"}


def test_references_become_parent_ids_of_articles_in_the_corpus() -> None:
    top = hit("psd2_rts_sca#art-26")
    top.payload["references"] = ["RTS2018/389:24", "RTS2018/389:26", "PSD2:97", "2015/849:3",
                                 "RTS2018/389:24"]  # fmt: skip
    # own article left out, act outside the corpus left out, duplicates removed
    assert ans.referenced_parents(top, ACTS) == ["psd2_rts_sca#art-24", "psd2#art-97"]
    assert ans.referenced_parents(hit("dora#art-19"), ACTS) == []  # no references


def test_reference_keys_come_from_the_regulation_short_names() -> None:
    corpus = Corpus.model_validate({"regulations": [
        {"id": "psd2_rts_sca", "short_name": "RTS 2018/389", "what": "x", "format": "html",
         "mode": "generated"},
        {"id": "nameless", "what": "x", "format": "html", "mode": "generated"},
    ]})  # fmt: skip
    assert ans.citation_acts(corpus) == {"RTS2018/389": "psd2_rts_sca"}


def test_the_cited_article_is_forced_outside_the_per_document_limit(monkeypatch: Any) -> None:
    monkeypatch.setattr(ans, "parent_chunks",
                        lambda client, coll, pid, lang: (None, [(0, pid)]))  # fmt: skip
    top = hit("psd2_rts_sca#art-26")
    top.payload["references"] = ["RTS2018/389:24"]
    hits = [top, hit("psd2_rts_sca#rct-18"), hit("psd2#rct-96"), hit("psd2_rts_sca#art-35")]
    cited = hit("psd2_rts_sca#art-24", 0.0)
    calls: list[Any] = []

    def fake_fetch(client: Any, coll: str, vector: list[float], parents: list[str],
                   docs: list[str], limit: int,
                   langue: str | None = None) -> list[Hit]:  # fmt: skip
        calls.append((parents, limit, langue))
        return [cited]

    monkeypatch.setattr(ans, "fetch_pinned", fake_fetch)
    sources = ans.choose_sources("q", "en", hits, qdrant=MagicMock(), collection="c",
                                 budget=1000, count=len, acts=ACTS, vector=[0.1])  # fmt: skip
    parents = [s.parent_id for s in sources]
    # Art. 24 joins although the document already has 2 ranked sources (Art. 26, Rec. 18)
    assert parents == ["psd2_rts_sca#art-26", "psd2_rts_sca#rct-18", "psd2#rct-96",
                       "psd2_rts_sca#art-24"]  # fmt: skip
    assert calls == [(["psd2_rts_sca#art-24"], 1, "en")]
    # off (no acts or no vector): the selection is unchanged
    plain = ans.choose_sources("q", "en", hits, qdrant=MagicMock(), collection="c",
                               budget=1000, count=len)  # fmt: skip
    assert "psd2_rts_sca#art-24" not in [s.parent_id for s in plain]


def test_an_uncapped_hit_does_not_use_a_place_of_its_document() -> None:
    cited = hit("dora#art-14")
    hits = [hit("dora#art-17"), hit("dora#art-11"), hit("dora#art-12"), policy("POL-001#s3")]
    chosen = [h.parent_id for h in ans.select_hits(hits, 5, 2, [cited], uncapped=[cited])]
    assert chosen == ["dora#art-17", "dora#art-11", "POL-001#s3", "dora#art-14"]
    capped = [h.parent_id for h in ans.select_hits(hits, 5, 2, [cited])]
    assert capped == ["dora#art-17", "POL-001#s3", "dora#art-14"]
