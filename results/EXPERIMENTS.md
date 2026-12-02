# Experiments
 
The measurements behind every number reported for the current corpus and pipeline, by
stage. Each run writes `results/<date>_<name>.json` (configuration, metrics, timing);
alternative configurations (baselines, variants tested and rejected) are in
`results/ablations/`. A target counts as met only when a file here shows it. All answer and retrieval figures are
on the 32 dev questions (the test set is not written yet). Not yet measured: multi-hop
questions, PII leaks in answers, cache.
 
## Masking
 
**File:** `2026-11-26_pii_masking.json`
 
| Measure | Result |
| :--- | :--- |
| Recall on planted values (seed 42 and held-out seed 43) | 1.0 for names (342), e-mails (342), phones (80), IBANs (62), secrets (62) |
| Planted values left in processed data | 0 |
| Register of ICT providers | 18 contacts, e-mails and phones masked; every provider name kept |
| False positives in the regulations | 108 words masked as person names over 24 files |
 
## Chunking
 
**File:** `2026-11-26_chunking_stats.json`. It predates the 2026-12-01 change to incident
chunks (a computed-durations line and the unit and classification fields): chunk counts
are unchanged; the 200 incident chunks are longer by that line.
 
| Measure | Result |
| :--- | :--- |
| Chunks (structure + semantic) | 6,886: regulations 6,222, policy sections 446, incidents 200, providers 18 |
| Tokens per chunk | median 195, P95 456, max 512 |
| Semantic threshold | 0.4561 (5th percentile of neighbour-sentence similarities) |
| Baselines | recursive 4,075 chunks (median 430; indexed), semantic-only 5,538 (median 250; not indexed) |
 
## Indexing
 
**Files:** `2026-11-28_indexing_structure_semantic.json` (embedding),
`2026-11-28_indexing_structure_semantic_2.json` (insertion). Information only: indexing is
offline. Both predate the 2026-12-01 re-embedding of the 200 incident chunks and three new
payload indexes (`unit`, `topic`, `classification`); the point count is unchanged.
 
| Measure | Result |
| :--- | :--- |
| Points | 6,886, one per chunk, `dense` (1024, cosine) and `sparse` vectors |
| Embedding (bge-m3, CPU) | 0.74 chunks/s, 174 tokens/s; peak memory 2.6 GB |
| Insertion (batches of 64) | median 97 ms; 6,886 points in 10.6 s |
 
## Golden dev set
 
32 questions, 16 EN and 16 FR: 16 factual (chosen from 32 Ragas single-hop candidates,
$0.049), 4 register, 4 policy compliance, 4 incident log (from the synthetic ground
truth), 4 out of corpus (by hand). Reference answers contain only what the question asks;
factual questions have fixed reference points, one fact each.
 
## Retrieval
 
**Files:** `2026-12-01_retrieval_dev.json` (structure + semantic),
`ablations/2026-12-02_retrieval_dev_recursive.json` (recursive baseline, collection
`reglens_recursive`, 4,075 points). 28 questions with evidence; a chunk is relevant when
its parent unit label is an expected evidence item, in either language.
 
| Chunking | Configuration | Recall@5 | Recall@10 | Recall@20 | MRR@10 |
| :--- | :--- | ---: | ---: | ---: | ---: |
| Structure + semantic | Dense | 0.762 | 0.905 | 0.905 | 0.788 |
| Structure + semantic | Hybrid (RRF, k = 60) | 0.845 | 0.863 | 0.934 | 0.832 |
| Structure + semantic | Hybrid + rerank (pool of 20) | 0.863 | 0.917 | 0.917 | 0.869 |
| Recursive | Dense | 0.762 | 0.780 | 0.833 | 0.683 |
| Recursive | Hybrid (RRF, k = 60) | 0.756 | 0.845 | 0.881 | 0.753 |
| Recursive | Hybrid + rerank (pool of 20) | 0.792 | 0.881 | 0.881 | 0.868 |

Both strategies are scored by chunk label, because in this pipeline the label drives
citations and parent expansion: a chunk labelled with the wrong unit would produce a
wrong citation. A recursive chunk spans unit boundaries and carries the label of the unit
holding most of its characters, so a short unit can have no chunk of its own; its
evidence then counts as not found. On dev this affects one question: dev-fac-04
(RTS 2024/1772 Art. 6, whose text sits in a chunk labelled Art. 7). The result file lists
such cases under `unlabelled_evidence`.
 
Structure + semantic, hybrid + rerank, per category (Recall@5 / MRR@10): factual 1.000 / 0.938 (16), policy
compliance 0.875 / 0.875 (4), register 0.750 / 0.800 (4), logs 0.417 / 0.661 (4).
Out-of-corpus questions, best reranker score: 0.009, 0.041, 0.094, 0.695 (NIS2, cited by
name in the corpus); lowest best score of a question with evidence: 0.327.

Pool of 10 tested (`ablations/2026-12-02_retrieval_dev_pool10.json`): it meets the Recall@5 rule but
loses evidence for 2 questions (source recall 0.982 → 0.929; dev-fac-06's evidence is
ranked 11-20 before reranking), for about 4-5 s less reranking. Pool kept at 20.
 
## Answers
 
**Files:** `2026-12-01_generation_dev.json` (answers, Faithfulness, Answer Relevance,
refusals), `2026-12-01_correctness_dev.json` (verdicts, key facts, correctness,
citations). Generator `mistralai/mistral-small-2603` (provider Mistral), judge
`google/gemini-3.1-flash-lite`, temperature 0, reranker int8, prompt hash `855e22af4a79`.
 
| Measure | Per category (n) | Overall | Macro | Target |
| :--- | :--- | ---: | ---: | :--- |
| Verdict accuracy | policy compliance 4/4, register 2/2, logs 2/3 | 8/9 | 0.889 | |
| Key-fact accuracy | policy compliance 11/11, logs 10/10, register 8/10 | 29/31 | 0.933 | |
| Source recall (28) | factual 1.000, logs 1.000, policy compliance 1.000, register 0.875 | 0.982 | 0.969 | |
| Answer correctness (factual, 16) | reference points covered 0.906; all points covered 12/16 | 0.906 | | |
| Faithfulness (28, 0 NaN) | factual 0.933, logs 0.900, register 0.894, policy compliance 0.850 | 0.911 | 0.894 | >= 0.85: met on dev |
| Answer Relevance (28, 0 NaN) | register 0.876, logs 0.836, factual 0.830, policy compliance 0.802 | 0.834 | 0.836 | >= 0.80: met on dev |
| Citation accuracy (19 mentions) | factual 11/11, policy compliance 2/4, logs 0/4 | 13/19 | | |
| Refusals | correct 4/4 (3 by score threshold, 1 by the model); false 0/28 | | | >= 90 % |
 
How each measure is computed:
- **Verdict accuracy:** the judge extracts the answer's conclusion per scope (e.g. DORA,
  unit policy), among the labels of the expected verdict's family, reason first.
  Out-of-corpus questions are excluded (their refusals are counted under Refusals).
- **Key-fact accuracy:** in code; required dates, times, ids and numbers, EN/FR formats
  normalised, alternative forms accepted; a number counts with its unit written after it
  (within 3 words, or glued: "4h") or before it in the same sentence.
- **Source recall:** in code; share of the question's evidence parent units among the 5
  sources the generator received.
- **Answer correctness:** the judge marks each fixed reference point covered, contradicted
  or missing (reason first; partly stated = missing).
- **Faithfulness, Answer Relevance:** Ragas with the judge, which reads each source
  exactly as the generator did; NaN scores are counted, not averaged.
- **Citation accuracy:** in code; each act and article named in a sentence must match the
  header of a source cited in that sentence. Comparisons and conclusions derived from
  cited sentences need no marker.

Fair packing tested (`ablations/2026-12-02_*_dev_packing.json`): verdicts 9/9 (dev-log-02 fixed),
but points covered 0.906 → 0.890 and Faithfulness 0.911 → 0.890; current packing kept.

Known limitations:
- **dev-log-02** (ON_TIME, expected LATE): the generator misreads the French wording of
  RTS 2025/301 Art. 5 ("le plus tôt possible, mais… dans un délai de quatre heures"); a
  one-off probe with the English text gave the correct verdict; also correct when the
  French rule is sent as an excerpt (packing test). Single case; to be checked on the
  test set.
- **Faithfulness and conclusions:** Ragas marks required compliance conclusions as
  unsupported (dev-pc-02: facts and comparison supported, conclusions not). Conclusions
  are measured by verdict accuracy.
- **Citation breaches:** 6 sentences name an article without an [S] marker, all in
  incident-log and policy-compliance answers.
- **dev-fac-14** (0.176 of points covered): the source is an excerpt of RTS 2024/1774
  Art. 27 that starts mid-article, so the answer covers only the review-history items.
- **dev-reg-02** (source recall 0.5): one of the two providers of the system is not among
  the sources, and the answer names only the other.
- **Small n:** 4 questions per template category; dev numbers were used for tuning and are
  optimistic.

## Latency
 
**File:** `2026-12-01_latency_dev.json`. 10 dev questions, cache off, live calls, mains
power; Intel Core i7-11370H (4 cores), CPU only, reranker int8; current prompt and source
rules (incident links included).
 
| Stage | Median | P95 | Target |
| :--- | ---: | ---: | :--- |
| Question embedding | 429 ms | 658 ms | |
| Search (dense + sparse + RRF + pool) | 62 ms | 103 ms | |
| Reranking, 20 chunks | 16.2 s | 22.1 s | |
| Sources and parent expansion | 98 ms | 189 ms | |
| Generation | 1.4 s | 2.0 s | |
| Time to first token | 17.3 s | 23.5 s | < 800 ms: not met |
| Total | 18.4 s | 24.4 s | < 3.5 s: not met |
 
Reranking on CPU is about 94 % of the time to first token.
 
## Judge agreement
 
**File:** `2026-12-01_agreement_dev.json`. Labels were drafted by a second language model
(a different family from the judge) and reviewed by the project owner, so this compares
the judge with reviewed model labels, not independent human annotation. Measured on an
earlier version of the answers and of the correctness judge; to be re-measured on the
test set with human labels.
 
| Comparison | n | Raw agreement | Cohen's kappa |
| :--- | ---: | ---: | ---: |
| Faithful (Faithfulness >= 0.8) | 28 | 0.893 | 0.727 |
| Correct (factual) | 16 | 1.000 | 1.000 |
| Verdict (per scope) | 10 | 1.000 | 1.000 |
 
All 3 disagreements are on Faithfulness; 2 are judge errors (a correct conclusion or a
reformulated statement judged unsupported).
 