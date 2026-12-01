# Generation evaluation (dev, 2026-12-01)

Generator `mistralai/mistral-small-2603` (providers ['mistral']), judge `google/gemini-3.1-flash-lite`, reranker int8 = True, refusal threshold 0.2, prompt `8e1f6abbdabf`. Questions: 32.

| Measure | Result |
| :--- | :--- |
| Faithfulness (answered questions) | 0.91 |
| Answer relevancy (answered questions) | 0.842 |
| Correct refusals (out-of-corpus) | 4/4 |
| False refusals (questions with evidence) | 0/28 |
| Answers with at least one citation | 27/28 |
| Cost | $0.0172 (generator $0.00746, judge $0.00973) |

| Category | n | Refused | Faithfulness | Answer relevancy | Cites evidence |
| :--- | ---: | ---: | ---: | ---: | ---: |
| factual | 16 | 0 | 0.903 | 0.834 | 16 |
| logs | 4 | 0 | 0.969 | 0.861 | 4 |
| out_of_corpus | 4 | 4 | None | None | 0 |
| policy_compliance | 4 | 0 | 0.938 | 0.784 | 3 |
| register | 4 | 0 | 0.854 | 0.909 | 4 |

| Stage | Median ms | P95 ms |
| :--- | ---: | ---: |
| context | 103.4 | 185.4 |
| dense | 9.9 | 33.5 |
| embed | 494.3 | 691.9 |
| fuse | 0.0 | 0.1 |
| generation | 1605.0 | 5482.0 |
| pool | 21.8 | 64.1 |
| rerank | 19048.7 | 23731.1 |
| sparse | 6.3 | 30.2 |
| total | 22056.1 | 27448.7 |
| ttft | 21238.3 | 26684.3 |
