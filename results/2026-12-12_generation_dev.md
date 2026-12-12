# Generation evaluation (dev, 2026-12-12)

Generator `mistralai/mistral-small-2603` (providers ['mistral']), judge `google/gemini-3.1-flash-lite`, reranker int8 = True, prompt `855e22af4a79`. Questions: 50.

| Measure | Result |
| :--- | :--- |
| Faithfulness (answered questions) | 0.897 (0 NaN, not averaged) |
| Answer relevancy (answered questions) | 0.818 (0 NaN, not averaged) |
| Correct refusals (out-of-corpus) | 14/14 (model 11, guard 3) |
| False refusals (questions with evidence) | 0/36 (model 0, guard 0) |
| Cost | $0.00029 (generator $0.00029, judge $0.0) |

| Category | n | Refused | Faithfulness | Answer relevancy |
| :--- | ---: | ---: | ---: | ---: |
| factual | 16 | 0 | 0.947 | 0.837 |
| logs | 4 | 0 | 0.9 | 0.836 |
| multi_hop | 8 | 0 | 0.818 | 0.748 |
| out_of_corpus | 14 | 14 | None | None |
| policy_compliance | 4 | 0 | 0.85 | 0.802 |
| register | 4 | 0 | 0.894 | 0.876 |

| Stage | Median ms | P95 ms |
| :--- | ---: | ---: |
| context | 129.8 | 129.8 |
| dense | 7.7 | 7.7 |
| embed | 462.8 | 462.8 |
| fuse | 0.1 | 0.1 |
| generation | 865.0 | 865.0 |
| pool | 15.1 | 15.1 |
| rerank | 18756.6 | 18756.6 |
| sparse | 26.5 | 26.5 |
| total | 20288.3 | 20288.3 |
| ttft | 20182.6 | 20182.6 |
