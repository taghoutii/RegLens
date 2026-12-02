# Generation evaluation (dev, 2026-12-02)

Generator `mistralai/mistral-small-2603` (providers ['mistral']), judge `google/gemini-3.1-flash-lite`, reranker int8 = True, refusal threshold 0.2, prompt `855e22af4a79`. Questions: 40.

| Measure | Result |
| :--- | :--- |
| Faithfulness (answered questions) | 0.882 (0 NaN, not averaged) |
| Answer relevancy (answered questions) | 0.819 (0 NaN, not averaged) |
| Correct refusals (out-of-corpus) | 4/4 |
| False refusals (questions with evidence) | 1/36 |
| Answers with at least one citation | 34/35 |
| Cost | $0.02179 (generator $0.00196, judge $0.01983) |

| Category | n | Refused | Faithfulness | Answer relevancy | Cites evidence |
| :--- | ---: | ---: | ---: | ---: | ---: |
| factual | 16 | 0 | 0.933 | 0.83 | 16 |
| logs | 4 | 0 | 0.9 | 0.836 | 4 |
| multi_hop | 8 | 1 | 0.769 | 0.762 | 7 |
| out_of_corpus | 4 | 4 | None | None | 0 |
| policy_compliance | 4 | 0 | 0.85 | 0.802 | 3 |
| register | 4 | 0 | 0.894 | 0.876 | 4 |

| Stage | Median ms | P95 ms |
| :--- | ---: | ---: |
| context | 63.1 | 71.6 |
| dense | 8.2 | 19.6 |
| embed | 532.1 | 578.5 |
| fuse | 0.1 | 0.1 |
| generation | 1339.0 | 2261.2 |
| pool | 14.1 | 36.9 |
| rerank | 14988.9 | 18055.1 |
| sparse | 5.6 | 18.6 |
| total | 17643.5 | 20016.8 |
| ttft | 16037.9 | 19196.8 |
