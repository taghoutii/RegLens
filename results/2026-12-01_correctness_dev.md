# Answer correctness (dev, 2026-12-01)

Answers from `2026-12-01_generation_dev.json`; judge `google/gemini-3.1-flash-lite`. Macro = categories weighted equally.

## Verdict accuracy (macro 0.917)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| logs | 3 | 2/3 | 0.667 |
| out_of_corpus | 4 | 4/4 | 1.0 |
| policy_compliance | 4 | 4/4 | 1.0 |
| register | 2 | 2/2 | 1.0 |

## Key-fact accuracy (macro 0.87)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| logs | 10 | 9/10 | 0.9 |
| policy_compliance | 11 | 10/11 | 0.909 |
| register | 10 | 8/10 | 0.8 |

## Answer correctness: score = reference points covered (mean per question); result = questions with all points covered (macro 0.906)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| factual | 16 | 12/16 | 0.906 |

## Faithfulness (macro 0.894)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| factual | 16 |  | 0.933 |
| logs | 4 |  | 0.9 |
| policy_compliance | 4 |  | 0.85 |
| register | 4 |  | 0.894 |

## Answer relevancy (macro 0.836)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| factual | 16 |  | 0.83 |
| logs | 4 |  | 0.836 |
| policy_compliance | 4 |  | 0.802 |
| register | 4 |  | 0.876 |

## Citation accuracy (macro 0.5)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| factual | 11 | 11/11 | 1.0 |
| logs | 4 | 0/4 | 0.0 |
| policy_compliance | 4 | 2/4 | 0.5 |

## Wrong citations

| Question | Act | Article | Cited | Status |
| :--- | :--- | ---: | :--- | :--- |
| dev-pc-01 | psd2_rts_sca | 4 |  | no_citation |
| dev-pc-01 | psd2_rts_sca | 4 |  | no_citation |
| dev-log-01 | dora_rts_incident_reporting | 5 |  | no_citation |
| dev-log-03 | dora | 19 |  | no_citation |
| dev-log-03 | dora | 19 |  | no_citation |
| dev-log-03 | dora | 19 |  | no_citation |
