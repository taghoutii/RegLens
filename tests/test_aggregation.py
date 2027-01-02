"""Counting questions: the projection, the query, and the personal data that must not be in it.

The behaviour is tested on records written into a temporary folder, so the suite does not
depend on whether anyone has generated the synthetic corpus on this machine. One test is
different and deliberately so: it reads the committed export and asserts the real schema
carries no forbidden column.
"""

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from reglens import aggregation as agg

INCIDENTS = [
    {"incident_id": "INC-0001", "system": "payments-gateway", "owning_unit": "Payments",
     "owning_unit_code": "BU-PAY",
     "severity": "high", "classification": "major", "detected_at": "2025-05-04T09:00:00Z",
     "hours_classification_to_report": 1.0, "hours_detection_to_report": 6.0,
     "policy_deadlines": {"initial_hours": 2, "initial_cap_hours": 12},
     "summary": "Ana Ruiz called about it", "reporter": "ana.ruiz@example.com"},
    {"incident_id": "INC-0002", "system": "crypto-wallet", "owning_unit": "Crypto Services",
     "owning_unit_code": "BU-CRY",
     "severity": "low", "classification": "non-major", "detected_at": "2025-06-11T09:00:00Z",
     "hours_classification_to_report": 5.0, "hours_detection_to_report": 6.0,
     "policy_deadlines": {"initial_hours": 2, "initial_cap_hours": 12}},
    {"incident_id": "INC-0003", "system": "payments-gateway", "owning_unit": "Payments",
     "owning_unit_code": "BU-PAY",
     "severity": "critical", "classification": "major", "detected_at": "2025-05-30T09:00:00Z",
     "hours_classification_to_report": 1.0, "hours_detection_to_report": 40.0,
     "policy_deadlines": {"initial_hours": 2, "initial_cap_hours": 12}},
]  # fmt: skip
PROVIDERS = [
    {"provider_id": "PRV-001", "name": "Corelink", "function": "Loan account management",
     "critical": True, "exit_plan": False, "contact": "ops@corelink.example",
     "lei": "5493001KJTIIGC8Y1R12"},
    {"provider_id": "PRV-002", "name": "Northwind", "function": "Crypto-asset custody",
     "critical": True, "exit_plan": True, "contact": "ops@northwind.example"},
]  # fmt: skip
POLICIES = [
    {"policy_id": "POL-001", "topic": "ict_incident", "language": "en", "compliant": False,
     "pii": ["Ana Ruiz"], "secrets": ["sk-test-123"], "file": "pol-001.md"},
    {"policy_id": "POL-002", "topic": "data_breach", "language": "fr", "compliant": True,
     "pii": [], "secrets": []},
]  # fmt: skip


@pytest.fixture
def ground_truth(tmp_path: Path) -> Path:
    folder = tmp_path / "ground_truth"
    folder.mkdir()
    for name, rows in (("incidents.json", INCIDENTS), ("register.json", PROVIDERS),
                       ("policies.json", POLICIES)):  # fmt: skip
        (folder / name).write_text(json.dumps(rows), encoding="utf-8")
    return folder


@pytest.fixture
def conn(ground_truth: Path) -> sqlite3.Connection:
    return agg.build(agg.project(ground_truth))


# --- the allowlist -------------------------------------------------------------------


def test_no_column_is_both_allowed_and_forbidden() -> None:
    for record, forbidden in agg.FORBIDDEN.items():
        assert not set(forbidden) & set(agg.COLUMNS[record]), record


def test_the_projection_keeps_only_the_allowlisted_columns(ground_truth: Path) -> None:
    records = agg.project(ground_truth)
    for record, rows in records.items():
        for row in rows:
            assert set(row) == set(agg.COLUMNS[record])


def test_the_projection_drops_personal_data(ground_truth: Path) -> None:
    """The planted values are in the source and must not survive the projection."""
    text = json.dumps(agg.project(ground_truth))
    for planted in ("Ana Ruiz", "ana.ruiz@example.com", "ops@corelink.example",
                    "sk-test-123", "5493001KJTIIGC8Y1R12", "Corelink"):  # fmt: skip
        assert planted not in text, planted


def test_the_built_schema_carries_no_forbidden_column(conn: sqlite3.Connection) -> None:
    for record, forbidden in agg.FORBIDDEN.items():
        columns = set(agg.column_names(conn, record))
        assert not columns & set(forbidden), record


def test_the_committed_export_carries_no_forbidden_column() -> None:
    """The real file, the one the API and the container read.

    The behaviour tests above use fixtures; this one is about the artefact in git, which is
    where a forbidden column would actually do harm.
    """
    path = agg.export_path(Path("data"))
    if not path.exists():
        pytest.fail(f"{path} is missing: run python scripts/export_aggregation.py and commit it")
    records = agg.load(path)  # raises if a row carries anything unexpected
    conn = agg.build(records)
    assert set(agg.table_names(conn)) == set(agg.COLUMNS)
    for record, forbidden in agg.FORBIDDEN.items():
        assert not set(agg.column_names(conn, record)) & set(forbidden), record
        assert records[record], f"{record} has no rows"
    text = path.read_text(encoding="utf-8")
    assert "@" not in text, "an address reached the committed export"


def test_load_refuses_a_row_with_an_extra_column(tmp_path: Path) -> None:
    """The file is in git and editable by hand, so its columns are checked, not trusted."""
    path = tmp_path / "aggregation.json"
    data: dict[str, list[dict[str, Any]]] = {r: [] for r in agg.COLUMNS}
    data["provider"] = [{"provider_id": "PRV-001", "contact": "ops@example.com"}]
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="contact"):
        agg.load(path)


def test_load_refuses_a_file_missing_a_record(tmp_path: Path) -> None:
    path = tmp_path / "aggregation.json"
    path.write_text(json.dumps({"incident": []}), encoding="utf-8")
    with pytest.raises(ValueError, match="no rows for"):
        agg.load(path)


def test_export_then_load_round_trips(ground_truth: Path, tmp_path: Path) -> None:
    out = tmp_path / "processed" / agg.EXPORT_NAME
    counts = agg.export(ground_truth, out)
    assert counts == {"incident": 3, "provider": 2, "policy": 2}
    assert agg.load(out) == agg.project(ground_truth)


# --- counting ------------------------------------------------------------------------


def test_a_count_returns_the_matches_their_ids_and_the_total(conn: sqlite3.Connection) -> None:
    n, matched, total = agg.count(conn, "incident", {"classification": "major"})
    assert (n, matched, total) == (2, ["INC-0001", "INC-0003"], 3)


def test_every_matching_id_is_returned_not_a_sample(conn: sqlite3.Connection) -> None:
    n, matched, _ = agg.count(conn, "incident", {})
    assert n == len(matched) == 3


def test_criteria_combine(conn: sqlite3.Connection) -> None:
    criteria = {"classification": "major", "owning_unit_code": "BU-PAY"}
    n, matched, _ = agg.count(conn, "incident", criteria)
    assert n == 2 and matched == ["INC-0001", "INC-0003"]


def test_a_month_is_taken_from_the_detection_date(conn: sqlite3.Connection) -> None:
    n, matched, _ = agg.count(conn, "incident", {"detected_month": "2025-05"})
    assert n == 2 and "INC-0002" not in matched


def test_lateness_is_measured_against_the_records_own_policy(conn: sqlite3.Connection) -> None:
    """INC-0002 missed the 2 h from classification, INC-0003 the 12 h from detection,
    INC-0001 neither. `late_initial` is either of them, which is what a user means."""
    assert agg.count(conn, "incident", {"late_classification": True})[1] == ["INC-0002"]
    assert agg.count(conn, "incident", {"late_detection": True})[1] == ["INC-0003"]
    assert agg.count(conn, "incident", {"late_initial": True})[1] == ["INC-0002", "INC-0003"]
    assert agg.count(conn, "incident", {"late_initial": False})[1] == ["INC-0001"]


def test_a_provider_count(conn: sqlite3.Connection) -> None:
    n, matched, total = agg.count(conn, "provider", {"critical": True, "exit_plan": False})
    assert (n, matched, total) == (1, ["PRV-001"], 2)


def test_a_policy_count(conn: sqlite3.Connection) -> None:
    assert agg.count(conn, "policy", {"compliant": False})[1] == ["POL-001"]


def test_a_criterion_naming_a_column_that_is_not_loaded_is_refused(
    conn: sqlite3.Connection,
) -> None:
    """Including one that exists in the source: not loaded means not queryable."""
    with pytest.raises(agg.UnknownCriterionError, match="contact"):
        agg.count(conn, "provider", {"contact": "ops@corelink.example"})


def test_an_unknown_record_is_refused(conn: sqlite3.Connection) -> None:
    with pytest.raises(agg.UnknownCriterionError, match="unknown record"):
        agg.count(conn, "customers", {})


def test_a_criterion_value_is_bound_and_never_becomes_sql(conn: sqlite3.Connection) -> None:
    """The column names are ours; the values come from the question and stay parameters."""
    n, matched, _ = agg.count(conn, "incident",
                              {"system": "'; DROP TABLE incident; --"})  # fmt: skip
    assert (n, matched) == (0, [])
    assert agg.count(conn, "incident", {})[2] == 3  # the table is still there


# --- the sentence --------------------------------------------------------------------


def test_the_sentence_states_the_count_the_total_and_the_criteria() -> None:
    text = agg.sentence(2, 3, "incident", {"classification": "major"}, "en")
    assert text == "2 of 3 incidents match: classification major."


def test_the_sentence_agrees_in_number() -> None:
    assert agg.sentence(1, 3, "incident", {}, "en").startswith("1 of 3 incident ")


def test_the_sentence_is_written_in_french_for_a_french_question() -> None:
    text = agg.sentence(2, 3, "policy", {"compliant": False}, "fr")
    assert text == "2 politiques sur 3 correspondent : conforme non."


def test_a_boolean_criterion_reads_as_a_word() -> None:
    assert "reported late yes" in agg.sentence(2, 3, "incident", {"late_initial": True}, "en")


def test_an_unknown_language_falls_back_to_english() -> None:
    assert agg.sentence(1, 2, "provider", {}, "de").endswith("provider match: -.")


# --- from a question to criteria -----------------------------------------------------


@pytest.fixture
def records(ground_truth: Path) -> dict[str, list[dict[str, Any]]]:
    return agg.project(ground_truth)


Records = dict[str, list[dict[str, Any]]]


def test_a_question_that_does_not_ask_for_a_count_is_refused(records: Records) -> None:
    """It names a record and a criterion and is still not a tally: the logs route answers it."""
    assert agg.resolve("Was INC-0001 reported on time under its own policy?", records) is None


def test_counting_something_that_is_not_a_record_is_refused(records: Records) -> None:
    """Hours and days are numbers written in a regulation, answered from the text."""
    for question in ("How many hours do we have to submit the initial notification?",
                     "How many days does the GDPR give us to notify a data breach?",
                     "Combien d'heures avons-nous pour notifier un incident majeur ?"):  # fmt: skip
        assert agg.resolve(question, records) is None, question


def test_the_counted_noun_decides_the_record_not_a_modifier(records: Records) -> None:
    """ "their own policy" names a second kind; only the thing counted is counted."""
    resolved = agg.resolve(
        "How many incidents missed the deadline set by their own policy?", records
    )
    assert resolved is not None
    assert resolved.record == "incident" and resolved.criteria == {"late_initial": True}


def test_a_value_is_understood_because_it_is_in_the_records(records: Records) -> None:
    """Nobody listed "crypto-wallet" anywhere: it is read from the rows."""
    resolved = agg.resolve("How many incidents affected the crypto wallet system?", records)
    assert resolved is not None and resolved.criteria == {"system": "crypto-wallet"}


def test_a_unit_can_be_named_or_coded(records: Records) -> None:
    by_name = agg.resolve("How many incidents does the Payments unit own?", records)
    by_code = agg.resolve("How many incidents are owned by BU-PAY?", records)
    assert by_name is not None and by_name.criteria == {"owning_unit": "Payments"}
    assert by_code is not None and by_code.criteria == {"owning_unit_code": "BU-PAY"}


def test_a_french_question_reaches_an_english_value(records: Records) -> None:
    """The records are written in English; the question is not."""
    resolved = agg.resolve("Combien d'incidents majeurs avons-nous ?", records)
    assert resolved is not None and resolved.criteria == {"classification": "major"}


def test_a_month_is_read_from_a_name_and_a_year(records: Records) -> None:
    named = agg.resolve("How many incidents were detected in May 2025?", records)
    iso = agg.resolve("How many incidents were detected in 2025-05?", records)
    assert named is not None and named.criteria == {"detected_month": "2025-05"}
    assert iso is not None and iso.criteria == {"detected_month": "2025-05"}


def test_a_month_without_a_year_is_not_a_criterion(records: Records) -> None:
    """There are several Mays in the log; counting one of them would be a guess."""
    resolved = agg.resolve("How many incidents were detected in May?", records)
    assert resolved is not None and resolved.criteria == {}


def test_a_negative_phrase_is_read_before_the_positive_one(records: Records) -> None:
    """ "no exit plan" contains "exit plan": the order of the phrases decides the answer."""
    without = agg.resolve("How many critical providers have no exit plan?", records)
    with_one = agg.resolve("How many providers have an exit plan?", records)
    assert without is not None and without.criteria == {"critical": True, "exit_plan": False}
    assert with_one is not None and with_one.criteria == {"exit_plan": True}


def test_one_column_asked_for_two_values_is_refused(records: Records) -> None:
    """Counting "major and non-major" is not a count anyone meant."""
    question = "How many incidents are major and non-major?"
    assert agg.resolve(question, records) is None


def test_a_count_with_no_criteria_is_still_a_count(records: Records) -> None:
    resolved = agg.resolve("How many incidents are on the log?", records)
    assert resolved is not None and resolved.record == "incident" and resolved.criteria == {}


def test_the_vocabulary_skips_identifiers(records: Records) -> None:
    """Record ids are not vocabulary: they would match a question about one record."""
    terms = agg.vocabulary(records)
    assert "inc 0001" not in terms["incident"]
    assert all("incident_id" != column for pairs in terms["incident"].values()
               for column, _ in pairs)  # fmt: skip


def test_normalise_flattens_what_the_data_and_a_question_disagree_on() -> None:
    assert agg.normalise("Crypto-Wallet") == agg.normalise("crypto wallet") == "crypto wallet"
    assert agg.normalise("data_breach") == "data breach"
    assert agg.normalise("détecté") == "detecte"
