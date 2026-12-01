"""Key facts, citation checks, verdict schema and kappa (no LLM, no Qdrant)."""

import pytest

from reglens.evaluation import correctness as cr
from reglens.evaluation.golden_set import Question

ALIASES = {"DORA": "dora", "2022/2554": "dora", "RTS 2025/301": "dora_rts_incident_reporting",
           "2025/301": "dora_rts_incident_reporting", "EMD2": "emd2", "DME2": "emd2",
           "2009/110": "emd2", "RTS 2018/389": "psd2_rts_sca"}  # fmt: skip


def test_dates_and_times_are_found_in_iso_timestamps_and_written_forms() -> None:
    answer = "Detected 2025-08-07T03:43:00Z [S1]. Classé le 7 août 2025 à 4 h 40."
    assert cr.facts_found([["2025-08-07 03:43"], ["2025-08-07 04:40"], ["2025-08-09 00:09"]],
                          answer) == [True, True, False]  # fmt: skip
    assert cr.facts_found([["2025-05-26"]], "on 26/05/2025 and May 3, 2024") == [True]


def test_numbers_with_units_accept_words_synonyms_and_a_few_words_between() -> None:
    answer = ("POL-051 blocks access after 10 consecutive failed attempts [S1]; the RTS "
              "allows at most five [S5]. Délai : cinq jours ouvrables ; within two hours "
              "and a 4-hour deadline; 50€ par opération.")  # fmt: skip
    facts = [["10 attempts"], ["5 business days"], ["2 hours"], ["4 hours"], ["50 EUR"],
             ["5 attempts"]]  # fmt: skip
    # "at most five" has no unit after it: not found
    assert cr.facts_found(facts, answer) == [True, True, True, True, True, False]


def test_a_unit_written_against_its_number_is_found() -> None:
    assert cr.facts_found([["4 hours"], ["24 hours"]], "au plus tôt 4h après, 24h max") == \
        [True, True]  # fmt: skip
    # a clock time stays a time, not a number of hours
    assert cr.facts_found([["10 hours"]], "envoyée à 10h58") == [False]


def test_a_number_written_after_its_unit_in_the_same_sentence_is_found() -> None:
    answer = ("The number of consecutive failed authentication attempts before blocking "
              "does not exceed five [S2]. Policy: 10.")  # fmt: skip
    assert cr.facts_found([["5 attempts"], ["10 attempts"]], answer) == [True, False]
    # the number can end the sentence
    assert cr.facts_found([["5 attempts"]], "attempts may not exceed five. Next.") == [True]
    # but not be part of a decimal number
    assert cr.facts_found([["5 attempts"]], "attempts: 2.5 on average") == [False]
    # another number in between, or a sentence end, breaks the link
    assert cr.facts_found([["5 attempts"]], "attempts after 10 days, then 5") == [False]
    assert cr.facts_found([["5 attempts"]], "Three attempts. Then 5 more") == [False]


def test_a_number_inside_a_bigger_number_or_a_citation_marker_is_not_found() -> None:
    assert cr.facts_found([["4 hours"], ["5 payments"]], "within 24 hours [S5] payments") == \
        [False, False]  # fmt: skip


def test_ids_and_names_match_as_whole_words_with_alternatives() -> None:
    answer = "Nimbus Cloud Services supports it, and the DSI Groupe depends on it."
    facts = [["PRV-001", "Nimbus Cloud Services"], ["BU-GIT", "Group IT", "DSI Groupe"],
             ["PRV-017", "Cobalt API Gateway"]]  # fmt: skip
    assert cr.facts_found(facts, answer) == [True, True, False]
    assert cr.facts_found([["PRV-001"]], "PRV-0012") == [False]


def ctx(label: str, title: str, doc_id: str) -> str:
    return f"[{label}] {title} ({doc_id}, en)\ntext"


def test_a_cited_source_with_the_same_act_and_article_is_correct() -> None:
    contexts = [ctx("S1", "POL-005 — 3. Reporting", "POL-005"),
                ctx("S4", "RTS 2025/301, Art. 5", "dora_rts_incident_reporting")]  # fmt: skip
    answer = ("Regulation rule: DORA RTS 2025/301, Art. 5(a) requires 4 hours [S4].\n"
              "Policy: 2 hours [S1].")  # fmt: skip
    res = cr.check_citations(answer, contexts, ALIASES)
    checks, bare = res.checks, res.bare
    assert [(c.act, c.article, c.status) for c in checks] == [
        ("dora_rts_incident_reporting", "5", "correct")]  # fmt: skip
    assert bare == 0


def test_an_excerpt_header_still_names_its_article() -> None:
    contexts = ["[S2] DORA, Art. 19 (excerpt) (dora, en)\ntext"]
    checks = cr.check_citations("DORA, Art. 19 requires it [S2].", contexts, ALIASES).checks
    assert [c.status for c in checks] == ["correct"]


def test_an_article_not_in_the_cited_source_header_is_wrong() -> None:
    contexts = [ctx("S1", "Incident log — INC-0010", "incident_log"),
                ctx("S3", "DORA, Art. 5", "dora")]  # fmt: skip
    answer = ("INC-0010 was reported within the 4-hour deadline set by RTS 2025/301, "
              "Art. 3(1) for initial notification [S1][S3].")  # fmt: skip
    checks = cr.check_citations(answer, contexts, ALIASES).checks
    assert [(c.act, c.article, c.status) for c in checks] == [
        ("dora_rts_incident_reporting", "3", "wrong_source")]  # fmt: skip


def test_act_after_the_article_bare_articles_and_markers_after_the_full_stop() -> None:
    contexts = [ctx("S3", "EMD2, Art. 7", "emd2")]
    answer = (
        "La directive 2009/110/CE (DME2), Art. 7(1) exige cinq jours. [S3]\n"
        "Selon l'art. 7(1) EMD2, c'est plus strict.\n"
        "Le responsable désigné en vertu de l'article 11(2) est protégé [S3]."
    )
    res = cr.check_citations(answer, contexts, ALIASES)
    checks, bare = res.checks, res.bare
    assert [(c.act, c.article, c.status) for c in checks] == [
        ("emd2", "7", "correct"), ("emd2", "7", "no_citation")]  # fmt: skip
    assert bare == 1  # "l'article 11(2)": no act named, not checked


def test_an_intro_sentence_takes_the_markers_of_its_list_items() -> None:
    contexts = [ctx("S1", "RTS 2024/1772, Art. 6", "dora_rts_incident_classification")]
    aliases = {"RTS 2024/1772": "dora_rts_incident_classification"}
    answer = ("Under Article 6 of RTS 2024/1772, assess whether the incident:\n"
              "- affects critical functions [S1];\n- is a malicious access [S1].\n"
              "Under Article 6 of RTS 2024/1772 nothing else is needed.")  # fmt: skip
    checks = cr.check_citations(answer, contexts, aliases).checks
    assert [c.status for c in checks] == ["correct", "no_citation"]  # no list after the 2nd
    numbered = ("Under Article 6 of RTS 2024/1772, assess whether the incident:\n"
                "1. Affects critical functions [S1].\n2. Is a malicious access [S1].")  # fmt: skip
    assert [c.status for c in cr.check_citations(numbered, contexts, aliases).checks] == \
        ["correct"]  # fmt: skip


def test_a_parenthesised_reference_quoted_from_the_cited_source_is_not_a_claim() -> None:
    body = "d) les critères des articles 1 er à 8 du règlement délégué (UE) 2024/1772"
    contexts = [f"[S1] RTS 2025/301, Art. 3 (dora_rts_incident_reporting, fr)\n{body}"]
    aliases = {"2024/1772": "dora_rts_incident_classification",
               "RTS 2025/301": "dora_rts_incident_reporting"}  # fmt: skip
    quoted = "d) les critères (Règlement délégué (UE) 2024/1772, Art. 1 à 8) remplis [S1]."
    res = cr.check_citations(quoted, contexts, aliases)
    assert res.checks == [] and res.quoted == 1
    # outside parentheses, the same mention is a claim about the cited source: wrong
    claim = "Le règlement 2024/1772, Art. 1 fixe les critères [S1]."
    assert [c.status for c in cr.check_citations(claim, contexts, aliases).checks] == \
        ["wrong_source"]  # fmt: skip


def test_the_judge_only_sees_the_labels_of_the_expected_family() -> None:
    assert cr.label_family("NO") == ["YES", "NO", "CANNOT_CONCLUDE"]
    assert cr.label_family("LATE") == ["ON_TIME", "LATE", "CANNOT_CONCLUDE"]
    scopes = {"DORA": cr.label_family("ON_TIME"), "policy": cr.label_family("LATE")}
    schema = cr.verdict_schema(scopes)["json_schema"]
    assert isinstance(schema, dict)
    body = schema["schema"]
    # the reason comes first, so the model writes it before choosing a label
    assert body["required"] == ["reason", "DORA", "policy"]
    assert list(body["properties"]) == ["reason", "DORA", "policy"]
    assert body["properties"]["DORA"]["enum"] == ["ON_TIME", "LATE", "CANNOT_CONCLUDE"]
    prompt = cr.verdict_messages("Was it on time?", "Yes.", scopes)[0]["content"]
    assert "ON_TIME" in prompt and "COMPLIANT" not in prompt
    assert "overall conclusion for that scope" in prompt


def test_a_single_expected_verdict_becomes_the_answer_scope() -> None:
    base = {"id": "q", "category": "logs", "language": "en", "question": "?", "evidence": [],
            "reference_answer": "r", "answer_source": "manual"}  # fmt: skip
    assert Question.model_validate({**base, "expected_verdict": "LATE"}).expected_verdict == \
        {"answer": "LATE"}  # fmt: skip
    q = Question.model_validate({**base, "expected_verdict": {"DORA": "ON_TIME",
                                                               "policy": "LATE"}})  # fmt: skip
    assert q.expected_verdict == {"DORA": "ON_TIME", "policy": "LATE"}


def test_an_answer_is_correct_only_when_every_reference_point_is_covered() -> None:
    def p(number: int, status: str) -> dict[str, object]:
        return {"number": number, "reason": "r", "status": status}

    assert cr.correctness_score([p(1, "covered"), p(2, "covered")], 2) == (True, 1.0)
    assert cr.correctness_score([p(1, "covered"), p(2, "missing")], 2) == (False, 0.5)
    assert cr.correctness_score([p(2, "contradicted"), p(1, "covered")], 2) == (False, 0.5)
    # unreadable reply, a point skipped or judged twice: not correct, no share
    assert cr.correctness_score([], 2) == (False, None)
    assert cr.correctness_score([p(1, "covered")], 2) == (False, None)
    assert cr.correctness_score([p(1, "covered"), p(1, "covered")], 2) == (False, None)
    schema = cr.correctness_schema(3)["json_schema"]
    assert isinstance(schema, dict)
    array = schema["schema"]["properties"]["points"]
    assert array["minItems"] == array["maxItems"] == 3
    items = array["items"]
    assert items["properties"]["number"]["enum"] == [1, 2, 3]
    assert items["properties"]["status"]["enum"] == ["covered", "contradicted", "missing"]
    assert list(items["properties"]) == items["required"] == ["number", "reason", "status"]


def test_the_correctness_judge_gets_the_fixed_numbered_points() -> None:
    prompt = cr.correctness_messages("Q?", ["First fact.", "Second fact."], "A.")[0]["content"]
    assert "1. First fact.\n2. Second fact." in prompt
    assert "counts as missing" in prompt and "Split the reference" not in prompt


def test_cohen_kappa() -> None:
    assert cr.cohen_kappa(["1", "1", "0", "0"], ["1", "1", "0", "0"]) == 1.0
    assert cr.cohen_kappa(["1", "0", "1", "0"], ["1", "1", "0", "0"]) == 0.0
    assert cr.cohen_kappa(["1", "1"], ["1", "1"]) is None  # one label only: undefined
    with pytest.raises(ValueError):
        cr.cohen_kappa(["1"], [])


def test_human_verdicts_are_read_with_or_without_scopes() -> None:
    assert cr.parse_human_verdict(" no ") == {"answer": "NO"}
    assert cr.parse_human_verdict("DORA=ON_TIME; policy=CANNOT_CONCLUDE") == \
        {"DORA": "ON_TIME", "policy": "CANNOT_CONCLUDE"}  # fmt: skip
    assert cr.parse_human_verdict("") == {}


def test_agreement_reports_counts_raw_share_and_kappa() -> None:
    result = cr.agreement(["1", "1", "0", "0"], ["1", "0", "0", "0"])
    assert result["counts"] == "3/4" and result["raw"] == 0.75 and result["kappa"] == 0.5
