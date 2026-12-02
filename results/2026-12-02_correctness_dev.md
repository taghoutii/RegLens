# Answer correctness (dev, 2026-12-02)

Answers from `2026-12-02_generation_dev.json`; judge `google/gemini-3.1-flash-lite`. Macro = categories weighted equally.

## Verdict accuracy (macro 0.889)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| logs | 3 | 2/3 | 0.667 |
| policy_compliance | 4 | 4/4 | 1.0 |
| register | 2 | 2/2 | 1.0 |

## Key-fact accuracy (macro 0.95)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| logs | 10 | 10/10 | 1.0 |
| multi_hop | 1 | 1/1 | 1.0 |
| policy_compliance | 11 | 11/11 | 1.0 |
| register | 10 | 8/10 | 0.8 |

## Answer correctness: score = reference points covered (mean per question); result = questions with all points covered (macro 0.731)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| factual | 16 | 12/16 | 0.906 |
| multi_hop | 7 | 2/7 | 0.555 |

## Faithfulness (macro 0.869)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| factual | 16 |  | 0.933 |
| logs | 4 |  | 0.9 |
| multi_hop | 7 |  | 0.769 |
| policy_compliance | 4 |  | 0.85 |
| register | 4 |  | 0.894 |

## Answer relevancy (macro 0.821)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| factual | 16 |  | 0.83 |
| logs | 4 |  | 0.836 |
| multi_hop | 7 |  | 0.762 |
| policy_compliance | 4 |  | 0.802 |
| register | 4 |  | 0.876 |

## Citation accuracy (macro 0.567)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| factual | 11 | 11/11 | 1.0 |
| logs | 4 | 0/4 | 0.0 |
| multi_hop | 13 | 10/13 | 0.769 |
| policy_compliance | 4 | 2/4 | 0.5 |

## Source recall (evidence parent units among the sources the generator received) (macro 0.887)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| factual | 16 |  | 1.0 |
| logs | 4 |  | 1.0 |
| multi_hop | 8 |  | 0.562 |
| policy_compliance | 4 |  | 1.0 |
| register | 4 |  | 0.875 |

## Wrong citations

| Question | Act | Article | Cited | Status |
| :--- | :--- | ---: | :--- | :--- |
| dev-mh-01 | psd2 | 83 | S1 | wrong_source |
| dev-mh-02 | psd2_rts_sca | 23 | S1 | wrong_source |
| dev-mh-03 | mica | 50 |  | no_citation |
| dev-pc-01 | psd2_rts_sca | 4 |  | no_citation |
| dev-pc-01 | psd2_rts_sca | 4 |  | no_citation |
| dev-log-01 | dora_rts_incident_reporting | 5 |  | no_citation |
| dev-log-03 | dora | 19 |  | no_citation |
| dev-log-03 | dora | 19 |  | no_citation |
| dev-log-03 | dora | 19 |  | no_citation |
