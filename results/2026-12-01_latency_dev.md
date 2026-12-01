# Generation evaluation (dev, 2026-12-01)

Generator `mistralai/mistral-small-2603` (providers ['mistral']), judge `google/gemini-3.1-flash-lite`, reranker int8 = True, refusal threshold 0.2, prompt `855e22af4a79`. Questions: 10.

| Measure | Result |
| :--- | :--- |
| Faithfulness (answered questions) | None (10 NaN, not averaged) |
| Answer relevancy (answered questions) | None (10 NaN, not averaged) |
| Correct refusals (out-of-corpus) | 0/0 |
| False refusals (questions with evidence) | 0/10 |
| Answers with at least one citation | 9/10 |
| Cost | $0.00326 (generator $0.00326, judge $0.0) |

| Category | n | Refused | Faithfulness | Answer relevancy | Cites evidence |
| :--- | ---: | ---: | ---: | ---: | ---: |
| factual | 3 | 0 | None | None | 3 |
| logs | 2 | 0 | None | None | 2 |
| policy_compliance | 3 | 0 | None | None | 2 |
| register | 2 | 0 | None | None | 2 |

| Stage | Median ms | P95 ms |
| :--- | ---: | ---: |
| context | 97.8 | 189.0 |
| dense | 15.1 | 27.9 |
| embed | 429.2 | 657.5 |
| fuse | 0.0 | 0.1 |
| generation | 1368.5 | 1970.4 |
| pool | 33.9 | 59.8 |
| rerank | 16211.2 | 22091.8 |
| sparse | 15.3 | 30.1 |
| total | 18406.7 | 24380.1 |
| ttft | 17346.1 | 23518.2 |
