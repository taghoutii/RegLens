# Generation evaluation (dev, 2026-12-01)

Generator `mistralai/mistral-small-2603` (providers ['mistral']), judge `google/gemini-3.1-flash-lite`, reranker int8 = True, refusal threshold 0.2, prompt `8e1f6abbdabf`. Questions: 32.

| Measure | Result |
| :--- | :--- |
| Faithfulness (answered questions) | 0.848 |
| Answer relevancy (answered questions) | 0.844 |
| Correct refusals (out-of-corpus) | 4/4 |
| False refusals (questions with evidence) | 0/28 |
| Answers with at least one citation | 27/28 |
| Cost | $0.06501 (generator $0.00724, judge $0.05777) |

| Category | n | Refused | Faithfulness | Answer relevancy | Cites evidence |
| :--- | ---: | ---: | ---: | ---: | ---: |
| factual | 16 | 0 | 0.903 | 0.834 | 16 |
| logs | 4 | 0 | 0.524 | 0.871 | 4 |
| out_of_corpus | 4 | 4 | None | None | 0 |
| policy_compliance | 4 | 0 | 0.938 | 0.784 | 3 |
| register | 4 | 0 | 0.866 | 0.917 | 4 |

| Stage | Median ms | P95 ms |
| :--- | ---: | ---: |
| context | 78.6 | 146.2 |
| dense | 9.9 | 33.5 |
| embed | 461.6 | 691.9 |
| fuse | 0.1 | 0.1 |
| generation | 1491.0 | 2074.0 |
| pool | 20.8 | 64.5 |
| rerank | 15492.4 | 23731.1 |
| sparse | 5.6 | 29.3 |
| total | 18057.0 | 26614.9 |
| ttft | 17084.4 | 25634.1 |
