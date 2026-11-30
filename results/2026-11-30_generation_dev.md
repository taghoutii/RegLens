# Generation evaluation (dev, 2026-11-30)

Generator `mistralai/mistral-small-2603` (providers ['mistral']), judge `google/gemini-3.1-flash-lite`, reranker int8 = True, refusal threshold 0.2, prompt `8e1f6abbdabf`. Questions: 32.

| Measure | Result |
| :--- | :--- |
| Faithfulness (answered questions) | 0.833 |
| Answer relevancy (answered questions) | 0.805 |
| Correct refusals (out-of-corpus) | 4/4 |
| False refusals (questions with evidence) | 2/28 |
| Answers with at least one citation | 25/26 |
| Cost | $0.01957 (generator $0.00334, judge $0.01623) |

| Category | n | Refused | Faithfulness | Answer relevancy | Cites evidence |
| :--- | ---: | ---: | ---: | ---: | ---: |
| factual | 16 | 0 | 0.904 | 0.834 | 16 |
| logs | 4 | 2 | 0.633 | 0.419 | 2 |
| out_of_corpus | 4 | 4 | None | None | 0 |
| policy_compliance | 4 | 0 | 0.579 | 0.767 | 3 |
| register | 4 | 0 | 0.902 | 0.921 | 4 |

| Stage | Median ms | P95 ms |
| :--- | ---: | ---: |
| context | 101.4 | 376.1 |
| dense | 15.7 | 25.4 |
| embed | 1301.9 | 1454.2 |
| fuse | 0.1 | 0.2 |
| generation | 1696.0 | 2429.0 |
| pool | 39.5 | 52.3 |
| rerank | 45121.7 | 53085.4 |
| sparse | 9.7 | 31.2 |
| total | 48206.3 | 56179.8 |
| ttft | 47350.3 | 55519.6 |
