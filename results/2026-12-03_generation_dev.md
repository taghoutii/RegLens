# Generation evaluation (dev, 2026-12-03)

Generator `mistralai/mistral-small-2603` (providers ['mistral']), judge `google/gemini-3.1-flash-lite`, reranker int8 = True, prompt `855e22af4a79`. Questions: 50.

| Measure | Result |
| :--- | :--- |
| Faithfulness (answered questions) | 0.897 (0 NaN, not averaged) |
| Answer relevancy (answered questions) | 0.818 (0 NaN, not averaged) |
| Correct refusals (out-of-corpus) | 14/14 (model 11, guard 3) |
| False refusals (questions with evidence) | 0/36 (model 0, guard 0) |
| Answers with at least one citation | 35/36 |
| Cost | $0.00029 (generator $0.00029, judge $0.0) |

| Category | n | Refused | Faithfulness | Answer relevancy | Cites evidence |
| :--- | ---: | ---: | ---: | ---: | ---: |
| factual | 16 | 0 | 0.947 | 0.837 | 16 |
| logs | 4 | 0 | 0.9 | 0.836 | 4 |
| multi_hop | 8 | 0 | 0.818 | 0.748 | 8 |
| out_of_corpus | 14 | 14 | None | None | 0 |
| policy_compliance | 4 | 0 | 0.85 | 0.802 | 3 |
| register | 4 | 0 | 0.894 | 0.876 | 4 |

| Stage | Median ms | P95 ms |
| :--- | ---: | ---: |
| context | 147.4 | 147.4 |
| dense | 10.0 | 10.0 |
| embed | 472.4 | 472.4 |
| fuse | 0.0 | 0.0 |
| generation | 883.0 | 883.0 |
| pool | 22.6 | 22.6 |
| rerank | 17149.8 | 17149.8 |
| sparse | 13.4 | 13.4 |
| total | 18725.8 | 18725.8 |
| ttft | 18570.6 | 18570.6 |
