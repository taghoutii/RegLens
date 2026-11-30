# Generation evaluation (dev, 2026-11-30)

Generator `mistralai/mistral-small-2603` (providers ['mistral']), judge `google/gemini-3.1-flash-lite`, reranker int8 = True, refusal threshold 0.2, prompt `8e1f6abbdabf`. Questions: 32.

| Measure | Result |
| :--- | :--- |
| Faithfulness (answered questions) | 0.869 |
| Answer relevancy (answered questions) | 0.774 |
| Correct refusals (out-of-corpus) | 4/4 |
| False refusals (questions with evidence) | 0/28 |
| Answers with at least one citation | 27/28 |
| Cost | $0.05181 (generator $0.00036, judge $0.05145) |

| Category | n | Refused | Faithfulness | Answer relevancy | Cites evidence |
| :--- | ---: | ---: | ---: | ---: | ---: |
| factual | 16 | 0 | 0.904 | 0.834 | 16 |
| logs | 4 | 0 | 0.6 | 0.395 | 4 |
| out_of_corpus | 4 | 4 | None | None | 0 |
| policy_compliance | 4 | 0 | 0.938 | 0.767 | 3 |
| register | 4 | 0 | 0.929 | 0.921 | 4 |

| Stage | Median ms | P95 ms |
| :--- | ---: | ---: |
| context | 142.9 | 142.9 |
| dense | 7.5 | 7.5 |
| embed | 476.0 | 476.0 |
| fuse | 0.1 | 0.1 |
| generation | 1271.0 | 1271.0 |
| pool | 15.9 | 15.9 |
| rerank | 17774.4 | 17774.4 |
| sparse | 5.5 | 5.5 |
| total | 19699.2 | 19699.2 |
| ttft | 18925.3 | 18925.3 |
