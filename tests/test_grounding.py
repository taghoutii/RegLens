"""Grounding check: answers that state what their sources do not contain (no LLM call)."""

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from reglens.generation import answer as ans
from reglens.generation.grounding import grounding_check

ALIASES = {"DORA": "dora", "2022/2554": "dora", "PSD2": "psd2", "2015/2366": "psd2"}
DORA_43 = ("[S1] DORA, Art. 43 (dora, en)\nDORA — Article 43 — Oversight fees\nThe Lead "
           "Overseer shall charge fees. The Commission shall adopt a delegated act by 17 July "
           "2024 to determine the amount of the fees.")  # fmt: skip
PSD2_RECITAL = ("[S1] PSD2, Recital 66 (psd2, en)\n(66) Different national practices "
                "concerning surcharging; Regulation (EU) 2015/751 caps interchange "
                "fees.")  # fmt: skip


def test_an_invented_date_is_caught() -> None:  # dev-ooc-05
    answer = ("Under the Instant Payments Regulation (EU) 2024/886, providers must offer "
              "instant credit transfers by **29 September 2024** [S1, Art. 3(1)].")  # fmt: skip
    assert grounding_check(answer, [PSD2_RECITAL], ALIASES) == ["date: 2024-09-29"]


def test_an_invented_percentage_is_caught() -> None:  # dev-ooc-11
    answer = "The caps under Regulation (EU) 2015/751 are 0.2% of the transaction value [S1]."
    assert grounding_check(answer, [PSD2_RECITAL], ALIASES) == ["percentage: 0.2%"]


def test_an_article_in_no_source_is_caught() -> None:  # dev-ooc-07
    answer = ("Article 43(1) DORA requires fees [S1]. The Commission adopts a delegated act "
              "by 17 July 2024 [S1]. Article 72 DORA is not present in the sources.")  # fmt: skip
    # Art. 43 is the source and its date is in it; only Art. 72 is ungrounded
    assert grounding_check(answer, [DORA_43], ALIASES) == ["article: dora Art. 72"]


def test_a_grounded_answer_passes() -> None:
    rule = ("[S1] RTS 2025/301, Art. 5 (dora_rts_incident_reporting, en)\nThe initial "
            "notification shall be submitted within 4 hours from the classification and no "
            "later than 24 hours from detection.")  # fmt: skip
    answer = ("The initial notification is due within four hours of classification and at "
              "the latest 24 h after detection [S1]. DORA Art. 43 sets fees [S2].")  # fmt: skip
    assert grounding_check(answer, [rule, DORA_43.replace("[S1]", "[S2]")], ALIASES) == []


def test_a_computed_incident_duration_counts_as_present() -> None:
    incident = ("[S1] Incident log — INC-0001 (incident_log, en)\nINC-0001 | detected "
                "2025-04-27T03:14:00Z\nComputed durations: detection to classification 2.25 h; "
                "classification to notification not notified\n2025-04-27T05:29:00Z "
                "classification (classified)")  # fmt: skip
    answer = ("INC-0001 was detected on 27 April 2025 and classified 2.25 hours later; it "
              "was not notified [S1].")  # fmt: skip
    assert grounding_check(answer, [incident], ALIASES) == []


def prepared() -> Any:
    source = ans.Source("S1", "psd2", "psd2#rct-66", "en", "PSD2, Recital 66",
                        PSD2_RECITAL.split("\n", 1)[1])  # fmt: skip
    return ans.Prepared("en", 0.9, [source], {"messages": []}, {})


def test_an_ungrounded_answer_becomes_the_refusal_flagged_as_the_guards() -> None:
    llm: Any = MagicMock()
    llm.chat = AsyncMock(return_value=MagicMock(text="The cap is 0.2% [S1]."))
    a = asyncio.run(ans.complete(prepared(), llm, ALIASES))
    assert a.refused and a.refused_by == "guard" and a.text == ans.REFUSAL["en"]
    assert a.ungrounded == ["percentage: 0.2%"] and a.cited == []
    # without aliases the check does not run
    plain = asyncio.run(ans.complete(prepared(), llm))
    assert not plain.refused and plain.refused_by is None


def test_a_refusal_of_the_generator_is_flagged_as_the_models() -> None:
    llm: Any = MagicMock()
    llm.chat = AsyncMock(return_value=MagicMock(text=ans.REFUSAL["en"]))
    a = asyncio.run(ans.complete(prepared(), llm, ALIASES))
    assert a.refused and a.refused_by == "model" and a.ungrounded == []
