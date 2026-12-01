# Answer correctness (dev, 2026-12-01)

Answers from `2026-12-01_generation_dev.json`; judge `google/gemini-3.1-flash-lite`. Macro = categories weighted equally.

## Verdict accuracy (macro 0.833)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| logs | 3 | 1/3 | 0.333 |
| out_of_corpus | 4 | 4/4 | 1.0 |
| policy_compliance | 4 | 4/4 | 1.0 |
| register | 2 | 2/2 | 1.0 |

## Key-fact accuracy (macro 0.77)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| logs | 10 | 6/10 | 0.6 |
| policy_compliance | 11 | 10/11 | 0.909 |
| register | 10 | 8/10 | 0.8 |

## Answer correctness (all reference points) (macro 0.938)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| factual | 16 | 15/16 | 0.938 |

## Faithfulness (macro 0.808)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| factual | 16 |  | 0.903 |
| logs | 4 |  | 0.524 |
| policy_compliance | 4 |  | 0.938 |
| register | 4 |  | 0.866 |

## Answer relevancy (macro 0.852)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| factual | 16 |  | 0.834 |
| logs | 4 |  | 0.871 |
| policy_compliance | 4 |  | 0.784 |
| register | 4 |  | 0.917 |

## Citation accuracy (macro 0.641)

| Category | n | Result | Score |
| :--- | ---: | ---: | ---: |
| factual | 13 | 12/13 | 0.923 |
| logs | 4 | 2/4 | 0.5 |
| policy_compliance | 4 | 2/4 | 0.5 |

## Wrong citations

| Question | Act | Article | Cited | Status |
| :--- | :--- | ---: | :--- | :--- |
| dev-fac-04 | dora_rts_incident_classification | 6 |  | no_citation |
| dev-pc-01 | psd2_rts_sca | 4 |  | no_citation |
| dev-pc-01 | psd2_rts_sca | 4 |  | no_citation |
| dev-log-01 | dora | 11 | S3 | wrong_source |
| dev-log-03 | dora | 19 | S5 | wrong_source |
