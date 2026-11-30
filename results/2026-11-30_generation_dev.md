# Generation evaluation (dev, 2026-11-30)

Generator `mistralai/mistral-small-2603` (providers ['mistral']), judge `google/gemini-3.1-flash-lite`, reranker int8 = True, refusal threshold 0.2, prompt `8e1f6abbdabf`. Questions: 32.

| Measure | Result |
| :--- | :--- |
| Faithfulness (answered questions) | 0.837 |
| Answer relevancy (answered questions) | 0.798 |
| Correct refusals (out-of-corpus) | 4/4 |
| False refusals (questions with evidence) | 1/28 |
| Answers with at least one citation | 26/27 |
| Cost | $0.07072 (generator $0.00778, judge $0.06294) |

| Category | n | Refused | Faithfulness | Answer relevancy | Cites evidence |
| :--- | ---: | ---: | ---: | ---: | ---: |
| factual | 16 | 0 | 0.942 | 0.836 | 16 |
| logs | 4 | 1 | 0.867 | 0.273 | 3 |
| out_of_corpus | 4 | 4 | None | None | 0 |
| policy_compliance | 4 | 0 | 0.49 | 0.905 | 3 |
| register | 4 | 0 | 0.743 | 0.93 | 4 |

| Stage | Median ms | P95 ms |
| :--- | ---: | ---: |
| context | 55.8 | 107.3 |
| dense | 9.2 | 28.3 |
| embed | 478.7 | 630.9 |
| fuse | 0.1 | 0.1 |
| generation | 1353.0 | 2657.4 |
| rerank | 15439.7 | 20817.9 |
| sparse | 5.9 | 23.3 |
| total | 17307.4 | 22991.2 |
| ttft | 16692.9 | 22142.9 |
