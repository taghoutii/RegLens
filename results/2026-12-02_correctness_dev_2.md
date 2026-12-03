# Answer correctness (dev, 2026-12-02)

Answers from `2026-12-02_generation_dev_2.json`; judge `google/gemini-3.1-flash-lite`. Macro = categories weighted equally.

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

## Answer correctness: score = reference points covered (mean per question); result = questions with all points covered (macro 0.775)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| factual | 16 | 13/16 | 0.921 |
| multi_hop | 8 | 1/8 | 0.629 |

## Faithfulness (macro 0.79)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| factual | 16 |  | 0.947 |
| logs | 4 |  | 0.9 |
| multi_hop | 8 |  | 0.818 |
| out_of_corpus | 3 |  | 0.333 |
| policy_compliance | 4 |  | 0.85 |
| register | 4 |  | 0.894 |

## Answer relevancy (macro 0.793)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| factual | 16 |  | 0.837 |
| logs | 4 |  | 0.836 |
| multi_hop | 8 |  | 0.748 |
| out_of_corpus | 3 |  | 0.661 |
| policy_compliance | 4 |  | 0.802 |
| register | 4 |  | 0.876 |

## Citation accuracy (macro 0.578)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| factual | 15 | 13/15 | 0.867 |
| logs | 4 | 0/4 | 0.0 |
| multi_hop | 14 | 12/14 | 0.857 |
| out_of_corpus | 3 | 2/3 | 0.667 |
| policy_compliance | 4 | 2/4 | 0.5 |

## Source recall (evidence parent units among the sources the generator received) (macro 0.925)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| factual | 16 |  | 1.0 |
| logs | 4 |  | 1.0 |
| multi_hop | 8 |  | 0.75 |
| policy_compliance | 4 |  | 1.0 |
| register | 4 |  | 0.875 |

## Wrong citations

| Question | Act | Article | Cited | Status |
| :--- | :--- | ---: | :--- | :--- |
| dev-fac-04 | dora_rts_incident_classification | 6 |  | no_citation |
| dev-fac-09 | emd2 | 5 |  | no_citation |
| dev-mh-01 | psd2 | 83 | S1 | wrong_source |
| dev-mh-03 | mica | 50 |  | no_citation |
| dev-pc-01 | psd2_rts_sca | 4 |  | no_citation |
| dev-pc-01 | psd2_rts_sca | 4 |  | no_citation |
| dev-log-01 | dora_rts_incident_reporting | 5 |  | no_citation |
| dev-log-03 | dora | 19 |  | no_citation |
| dev-log-03 | dora | 19 |  | no_citation |
| dev-log-03 | dora | 19 |  | no_citation |
| dev-ooc-07 | dora | 72 |  | no_citation |
