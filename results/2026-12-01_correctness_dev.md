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

## Answer correctness (all reference points) (macro 0.938)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| factual | 16 | 15/16 | 0.938 |

## Faithfulness (macro 0.916)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| factual | 16 |  | 0.903 |
| logs | 4 |  | 0.969 |
| policy_compliance | 4 |  | 0.938 |
| register | 4 |  | 0.854 |

## Answer relevancy (macro 0.847)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| factual | 16 |  | 0.834 |
| logs | 4 |  | 0.861 |
| policy_compliance | 4 |  | 0.784 |
| register | 4 |  | 0.909 |

## Citation accuracy (macro 0.697)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| factual | 13 | 12/13 | 0.923 |
| logs | 3 | 2/3 | 0.667 |
| policy_compliance | 4 | 2/4 | 0.5 |

## Wrong citations

| Question | Act | Article | Cited | Status |
| :--- | :--- | ---: | :--- | :--- |
| dev-fac-04 | dora_rts_incident_classification | 6 |  | no_citation |
| dev-pc-01 | psd2_rts_sca | 4 |  | no_citation |
| dev-pc-01 | psd2_rts_sca | 4 |  | no_citation |
| dev-log-01 | dora_rts_incident_reporting | 5 |  | no_citation |
