# Generation evaluation (dev, 2026-12-02)

Generator `mistralai/mistral-small-2603` (providers ['mistral']), judge `google/gemini-3.1-flash-lite`, reranker int8 = True, prompt `855e22af4a79`. Questions: 50.

| Measure | Result |
| :--- | :--- |
| Faithfulness (answered questions) | 0.853 (0 NaN, not averaged) |
| Answer relevancy (answered questions) | 0.806 (0 NaN, not averaged) |
| Correct refusals (out-of-corpus) | 11/14 |
| False refusals (questions with evidence) | 0/36 |
| Answers with at least one citation | 38/39 |
| Cost | $0.01248 (generator $0.00374, judge $0.00873) |

| Category | n | Refused | Faithfulness | Answer relevancy | Cites evidence |
| :--- | ---: | ---: | ---: | ---: | ---: |
| factual | 16 | 0 | 0.947 | 0.837 | 16 |
| logs | 4 | 0 | 0.9 | 0.836 | 4 |
| multi_hop | 8 | 0 | 0.818 | 0.748 | 8 |
| out_of_corpus | 14 | 11 | 0.333 | 0.661 | 0 |
| policy_compliance | 4 | 0 | 0.85 | 0.802 | 3 |
| register | 4 | 0 | 0.894 | 0.876 | 4 |

| Stage | Median ms | P95 ms |
| :--- | ---: | ---: |
| context | 74.6 | 136.4 |
| dense | 9.2 | 28.9 |
| embed | 481.3 | 682.4 |
| fuse | 0.1 | 0.1 |
| generation | 635.5 | 1349.6 |
| pool | 13.8 | 47.5 |
| rerank | 15756.4 | 22063.7 |
| sparse | 6.7 | 31.1 |
| total | 16827.5 | 23379.1 |
| ttft | 16754.7 | 23159.3 |
