"""Shared text helpers: normalisation, fact forms, act/article mentions (EN and FR)."""

from reglens.text_facts import (
    ARTICLE,
    act_near,
    form_found,
    normalise,
    sentences,
    source_articles,
    source_quotes,
)

ALIASES = {"DORA": "dora", "2022/2554": "dora", "RTS 2025/301": "dora_rts_incident_reporting",
           "2025/301": "dora_rts_incident_reporting", "DSP2": "psd2", "PSD2": "psd2"}  # fmt: skip


def test_dates_become_iso_in_english_french_and_numeric_forms() -> None:
    assert "2024-05-03" in normalise("by May 3, 2024")
    assert "2025-08-07" in normalise("classé le 7 août 2025")
    assert "2025-05-26" in normalise("le 26/05/2025")
    assert "2025-08-07 03:43" in normalise("detected 2025-08-07T03:43:00Z [S1]")


def test_times_number_words_units_and_decimal_commas_are_normalised() -> None:
    assert "04:40" in normalise("à 4 h 40")
    assert normalise("within 4h") == "within 4 h"
    assert normalise("cinq jours ouvrables") == "5 jours ouvrables"
    assert normalise("un plafond de 0,2 %") == "un plafond de 0.2 %"
    assert normalise("Report it [S1][S2, Art. 5].").strip() == "report it ."


def test_numbers_with_units_are_found_after_or_before_their_number() -> None:
    assert form_found("4 hours", normalise("within 4h of classification"))
    assert form_found("4 hours", normalise("dans un délai de quatre heures"))
    assert form_found("10 attempts", normalise("after 10 consecutive failed attempts"))
    assert form_found("5 attempts", normalise("attempts before blocking may not exceed five"))
    assert form_found("50 EUR", normalise("50€ par opération"))
    # not part of a bigger or decimal number
    assert not form_found("4 hours", normalise("within 24 hours"))
    assert not form_found("2 hours", normalise("within 2.5 hours"))


def mentions(sentence: str) -> list[tuple[str | None, str]]:
    found, previous_end = [], 0
    for m in ARTICLE.finditer(sentence):
        found.append((act_near(sentence, m.start(), m.end(), previous_end, ALIASES), m[1]))
        previous_end = m.end()
    return found


def test_article_mentions_take_the_nearest_act_in_english_and_french() -> None:
    assert mentions("Under RTS 2025/301, Art. 5 the notification is due.") == [
        ("dora_rts_incident_reporting", "5")]  # fmt: skip
    assert mentions("Selon l'art. 7(1) DSP2, le prestataire rembourse.") == [("psd2", "7")]
    assert mentions("Article 19 of Regulation (EU) 2022/2554 applies.") == [("dora", "19")]
    assert mentions("Article 3 sets the scope.") == [(None, "3")]  # bare: no act named


def test_sentences_keep_a_trailing_marker_with_its_sentence() -> None:
    parts = sentences("Rule A applies. [S1] Rule B applies [S2].\n- item [S3]")
    assert len(parts) == 3 and "[S1]" in parts[0] and "[S2]" in parts[1]


def test_source_headers_and_quoted_articles() -> None:
    blocks = ["[S1] DORA, Art. 19 (dora, en)\nArticle 19 — Reporting ...",
              "[S2] RTS 2025/301, Art. 5 (excerpt) (dora_rts_incident_reporting, fr)\n...",
              "[S3] PSD2, Recital 66 (psd2, en)\nas laid down in Article 62 of PSD2"]  # fmt: skip
    assert source_articles(blocks) == {"S1": ("dora", "19"),
                                       "S2": ("dora_rts_incident_reporting", "5")}  # fmt: skip
    assert source_quotes(blocks[2], "psd2", "62", ALIASES)
    assert not source_quotes(blocks[2], "psd2", "63", ALIASES)
