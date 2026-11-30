# Generation evaluation (dev, 2026-11-30)

Generator `mistralai/mistral-small-2603` (providers ['mistral']), judge `google/gemini-3.1-flash-lite`, reranker int8 = True, refusal threshold 0.2, prompt `8e1f6abbdabf`. Questions: 10.

| Measure | Result |
| :--- | :--- |
| Faithfulness (answered questions) | None |
| Answer relevancy (answered questions) | None |
| Correct refusals (out-of-corpus) | 0/0 |
| False refusals (questions with evidence) | 0/10 |
| Answers with at least one citation | 8/10 |
| Cost | $0.00286 (generator $0.00286, judge $0.0) |

| Category | n | Refused | Faithfulness | Answer relevancy | Cites evidence |
| :--- | ---: | ---: | ---: | ---: | ---: |
| factual | 3 | 0 | None | None | 3 |
| logs | 2 | 0 | None | None | 2 |
| policy_compliance | 3 | 0 | None | None | 2 |
| register | 2 | 0 | None | None | 1 |

| Stage | Median ms | P95 ms |
| :--- | ---: | ---: |
| context | 56.5 | 105.9 |
| dense | 10.1 | 25.4 |
| embed | 374.6 | 546.6 |
| fuse | 0.0 | 0.1 |
| generation | 1379.0 | 1993.8 |
| pool | 29.4 | 60.2 |
| rerank | 15972.7 | 19428.8 |
| sparse | 5.7 | 28.5 |
| total | 17887.5 | 21512.3 |
| ttft | 16980.3 | 20666.7 |
