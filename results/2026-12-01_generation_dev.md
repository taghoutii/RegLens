# Generation evaluation (dev, 2026-12-01)

Generator `mistralai/mistral-small-2603` (providers ['mistral']), judge `google/gemini-3.1-flash-lite`, reranker int8 = True, refusal threshold 0.2, prompt `855e22af4a79`. Questions: 32.

| Measure | Result |
| :--- | :--- |
| Faithfulness (answered questions) | 0.911 |
| Answer relevancy (answered questions) | 0.834 |
| Correct refusals (out-of-corpus) | 4/4 |
| False refusals (questions with evidence) | 0/28 |
| Answers with at least one citation | 27/28 |
| Cost | $0.08369 (generator $0.00964, judge $0.07405) |

| Category | n | Refused | Faithfulness | Answer relevancy | Cites evidence |
| :--- | ---: | ---: | ---: | ---: | ---: |
| factual | 16 | 0 | 0.933 | 0.83 | 16 |
| logs | 4 | 0 | 0.9 | 0.836 | 4 |
| out_of_corpus | 4 | 4 | None | None | 0 |
| policy_compliance | 4 | 0 | 0.85 | 0.802 | 3 |
| register | 4 | 0 | 0.894 | 0.876 | 4 |

| Stage | Median ms | P95 ms |
| :--- | ---: | ---: |
| context | 76.4 | 154.8 |
| dense | 9.3 | 26.2 |
| embed | 437.0 | 627.5 |
| fuse | 0.0 | 0.1 |
| generation | 1545.0 | 2267.0 |
| pool | 15.7 | 68.7 |
| rerank | 15284.8 | 18045.7 |
| sparse | 6.2 | 30.3 |
| total | 17442.6 | 20797.5 |
| ttft | 16637.5 | 19418.1 |
