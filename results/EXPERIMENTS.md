# Experiments
 
The measurements behind every number reported for the current corpus, by pipeline stage.
Each run writes `results/<date>_<name>.json` (configuration, metrics, timing). A target
counts as met only when a file here shows it.
 
Measured on the 32 dev questions only (the test set is not written yet). Not yet
measured: multi-hop questions, PII leaks, cache.
 
## Download
 
12 regulations in EN and FR: 24 HTML files, 16 MB. Each file is checked for content type,
size and an expected marker. Printed by `scripts/download_corpus.py`; no result file.
 
## Masking
 
**Goal:** no planted personal data reaches the processed data.
**File:** `2026-11-26_pii_masking.json`
 
| Measure | Result |
| :--- | :--- |
| Recall on planted values (seed 42 and held-out seed 43) | 1.0 for names (342), e-mails (342), phones (80), IBANs (62) and secrets (62) |
| Planted values left in processed data | 0 |
| Register of ICT providers | 18 contacts, 18 e-mails and 18 phones, all masked; every provider name kept |
| False positives in the regulations | 108 words masked as person names over the 24 files (e.g. "Instructions", "Charter") |
 
Name detection is skipped in the register's `Provider name:` field, where it read two
company names as people.
 
## Chunking
 
**Goal:** token statistics per strategy and document type, used to size the embedding and
compare strategies.
**File:** `2026-11-26_chunking_stats.json`
 
### Main strategy (structure + semantic)
 
| Measure | Result |
| :--- | :--- |
| Chunks | 6,886 over 88 documents |
| Tokens per chunk | median 195, P95 456, max 512 |
| By type (chunks, median tokens) | regulations 6,222 (208), policy sections 446 (65), incidents 200 (180), providers 18 (320) |
| Context line | on 4,483 chunks, median 16 tokens |
| Semantic threshold | 0.4561, the 5th percentile of 4,673 neighbour-sentence similarities |
| Cuts in units over 512 tokens | 712: 89 at a topic change, 623 forced by the 512 limit |
 
### Comparison strategies
 
| Strategy | Chunks | Median tokens |
| :--- | ---: | ---: |
| Recursive | 4,075 | 430 |
| Semantic-only | 5,538 | 250 |
 
### Cost
 
bge-m3 on CPU: 3.7 sentences/s, 2.2 GB of weights, 3.2 GB peak memory. Sentence vectors
are cached in `data/cache/`, so a rebuild only embeds new or changed sentences.
 
### Cross-references
 
Most cited acts (main strategy, both languages). Used to size the multi-hop questions.
 
| Act | References | Citing chunks |
| :--- | ---: | ---: |
| MiCA | 1,342 | 540 |
| PSD2 | 1,151 | 322 |
| AMLR | 1,049 | 295 |
| GDPR | 881 | 319 |
| AI Act | 780 | 351 |
| DORA | 572 | 397 (171 in other acts) |

## Indexing

**Goal:** embedding cost of the main strategy and insertion time into Qdrant (information
only: indexing is offline, so neither is a target).
**Files:** `2026-11-28_indexing_structure_semantic.json` (embedding),
`2026-11-28_indexing_structure_semantic_2.json` (insertion, all vectors reused)

| Measure | Result |
| :--- | :--- |
| Points in `reglens_structure_semantic` | 6,886 (one per chunk), named `dense` (1024, cosine) and `sparse` vectors |
| Embedded text | context line + chunk text, max length 1024, 0 truncated |
| Embedding (bge-m3 dense + sparse, CPU, 8 threads) | 6,518 chunks computed in 8,782 s: 0.74 chunks/s, 174 tokens/s (368 reused from a timing sample) |
| Sparse terms per chunk | median 70, max 232 |
| Peak memory | 2.6 GB |
| Insertion, batches of 64, precomputed vectors (REST) | median 97 ms, P95 140 ms; 6,886 points in 10.6 s |

Qdrant is addressed as `127.0.0.1`, not `localhost`: on Windows `localhost` tries IPv6
first, and the container listens on IPv4 only, which added about 2 s to every request.

Vectors are kept in `data/cache/vectors/`, so a rerun embeds only new or changed chunks.
The baselines are not indexed; a 300-chunk sample puts each at about 140 minutes on CPU.

## Retrieval

Golden dev set: 32 questions; 16 Ragas questions chosen from 32 candidates (generation cost $0.05).

**Goal:** what each retrieval stage adds, on the dev golden set (28 questions with
evidence; the 4 out-of-corpus questions are left out). A chunk is relevant when its
parent unit is an expected evidence item, in either language.
**File:** `2026-11-30_retrieval_dev.json` (bge-m3, bge-reranker-v2-m3 int8, 20 candidates,
RRF k = 60)

| Configuration | Category | n | Recall@5 | Recall@10 | MRR@10 |
| :--- | :--- | ---: | ---: | ---: | ---: |
| Dense | all | 28 | 0.750 | 0.887 | 0.735 |
| Hybrid (RRF) | all | 28 | 0.833 | 0.863 | 0.829 |
| Hybrid + rerank | all | 28 | 0.827 | 0.934 | 0.898 |
| Dense | factual | 16 | 0.875 | 1.000 | 0.846 |
| Hybrid (RRF) | factual | 16 | 0.938 | 0.938 | 0.906 |
| Hybrid + rerank | factual | 16 | 1.000 | 1.000 | 0.969 |
| Dense | policy compliance | 4 | 0.625 | 0.875 | 0.508 |
| Hybrid (RRF) | policy compliance | 4 | 0.875 | 0.875 | 0.583 |
| Hybrid + rerank | policy compliance | 4 | 0.625 | 1.000 | 1.000 |
| Dense | register | 4 | 0.750 | 0.875 | 0.875 |
| Hybrid (RRF) | register | 4 | 0.750 | 0.875 | 0.800 |
| Hybrid + rerank | register | 4 | 0.750 | 1.000 | 0.800 |
| Dense | logs | 4 | 0.375 | 0.458 | 0.375 |
| Hybrid (RRF) | logs | 4 | 0.458 | 0.542 | 0.792 |
| Hybrid + rerank | logs | 4 | 0.417 | 0.542 | 0.608 |

Out-of-corpus questions, best reranker score: 0.009, 0.057, 0.131 and 0.695 (NIS2, cited
by name in the corpus); lowest best score of a question with evidence: 0.250. Latency per
question (median): embedding 467 ms, dense search 18 ms, sparse search 8 ms, reranking of
20 chunks 16.6 s on CPU.

## Answers (final system)

**Goal:** quality, refusals and latency of the full pipeline on the 32 dev questions:
hybrid search + rerank (top 20) -> refusal if the best reranker score is below 0.2 ->
5 sources, at most 2 per document and at least 1 regulation -> parent expansion
(<= 1,500 tokens) -> cited answer. Faithfulness and Answer Relevance are scored by Ragas
with the judge model on answered questions only.
**Files:** `2026-11-30_generation_dev.json` and `.md` (generator
`mistralai/mistral-small-2603`, provider Mistral only; judge `google/gemini-3.1-flash-lite`;
temperature 0; reranker int8; prompt hash `8e1f6abbdabf`)

| Measure | Result | Target |
| :--- | :--- | :--- |
| Faithfulness (27 answered) | 0.837 (factual 0.942, logs 0.867, register 0.743, policy compliance 0.490) | >= 0.85: not met |
| Answer Relevance (27 answered) | 0.798 | >= 0.80: not met |
| Correct refusals (out-of-corpus) | 4/4 (3 by the score threshold, 1 by the model) | >= 90 % (4 questions only) |
| False refusals (questions with evidence) | 1/28 (the expected incident was not retrieved) | |
| Answers with at least one citation | 26/27 | |
| Embedding (median / P95) | 479 / 631 ms | |
| Search, dense + sparse + RRF (median) | 15 ms | |
| Reranking, 20 chunks, CPU (median / P95) | 15.4 / 20.8 s | |
| Time to first token (median / P95) | 16.7 / 22.1 s | < 800 ms: not met |
| Total per question (median / P95) | 17.3 / 23.0 s | < 3.5 s: not met |
| Cost of the run | $0.071 (generator $0.008, judge $0.063) | |

Latency covers the 25 answers generated live (answers read from the response cache are
left out). Reranking on CPU is almost all of the time to first token. Weakest category:
policy compliance, where the model sometimes states a rule that is in the policy but not
in the cited article (e.g. a 4-hour limit attributed to DORA Art. 19).

