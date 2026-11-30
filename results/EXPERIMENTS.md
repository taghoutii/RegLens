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

Golden dev set: 32 questions, 16 EN and 16 FR. 16 factual questions were chosen from 32
Ragas single-hop candidates (judge model; generation cost $0.049 over 96 calls, pilot
included). 16 were written from the synthetic ground truth or by hand: 4 register, 4
policy compliance, 4 incident log, 4 out of corpus.

**Goal:** what each retrieval stage adds, on the dev golden set (28 questions with
evidence; the 4 out-of-corpus questions are left out). A chunk is relevant when its
parent unit is an expected evidence item, in either language.
**File:** `2026-11-30_retrieval_dev.json` (bge-m3, bge-reranker-v2-m3 int8, RRF k = 60)

Dense and hybrid: top 20 of their own list. Hybrid + rerank reranks a pool of at most 20
candidates: the chunks of incident, provider or policy ids written in the question (at
most 4, the most similar to the question), general hybrid hits up to 12 with them, and 8
hybrid hits among regulations only.

| Configuration | Category | n | Recall@5 | Recall@10 | Recall@20 | MRR@10 |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| Dense | all | 28 | 0.750 | 0.887 | 0.905 | 0.735 |
| Hybrid (RRF) | all | 28 | 0.833 | 0.863 | 0.934 | 0.829 |
| Hybrid + rerank (pool) | all | 28 | 0.863 | 0.917 | 0.917 | 0.868 |
| Dense | factual | 16 | 0.875 | 1.000 | 1.000 | 0.846 |
| Hybrid (RRF) | factual | 16 | 0.938 | 0.938 | 1.000 | 0.906 |
| Hybrid + rerank (pool) | factual | 16 | 1.000 | 1.000 | 1.000 | 0.938 |
| Dense | policy compliance | 4 | 0.625 | 0.875 | 0.875 | 0.508 |
| Hybrid (RRF) | policy compliance | 4 | 0.875 | 0.875 | 1.000 | 0.583 |
| Hybrid + rerank (pool) | policy compliance | 4 | 0.875 | 1.000 | 1.000 | 0.875 |
| Dense | register | 4 | 0.750 | 0.875 | 1.000 | 0.875 |
| Hybrid (RRF) | register | 4 | 0.750 | 0.875 | 1.000 | 0.800 |
| Hybrid + rerank (pool) | register | 4 | 0.750 | 0.875 | 0.875 | 0.800 |
| Dense | logs | 4 | 0.375 | 0.458 | 0.458 | 0.375 |
| Hybrid (RRF) | logs | 4 | 0.458 | 0.542 | 0.542 | 0.792 |
| Hybrid + rerank (pool) | logs | 4 | 0.417 | 0.542 | 0.542 | 0.653 |

Ids were pinned for 4 questions (the 4 incident-log questions, 1 chunk each).
Out-of-corpus questions, best reranker score: 0.009, 0.041, 0.094, 0.695 (the last is NIS2, cited by name in the
corpus); lowest best score of a question with evidence: 0.327.
Latency per question (median, laptop on battery): embedding 1235 ms,
dense search 19 ms, sparse search 14 ms,
pool 41 ms, reranking of 20 chunks 39.8 s on CPU.

## Answers (final system)

**Goal:** quality, refusals and latency of the full pipeline on the 32 dev questions:
hybrid search -> rerank pool of 20 (pinned ids, general and regulation-only hits) ->
refusal if the best reranker score is below 0.2 -> 5 sources, at most 2 per document, at
least 1 regulation, and the record or policy of any id written in the question -> parent
expansion (<= 1,500 tokens) -> cited answer.
Faithfulness and Answer Relevance are scored by Ragas with the judge model on answered
questions only; the judge reads each source exactly as the generator did (header with the
act and article, then the parent-expanded text). A refusal is an answer that is exactly
the refusal sentence; a partial answer that contains it counts as an answer.
**Files:** `2026-11-30_generation_dev.json` and `.md` (quality),
`2026-11-30_latency_dev.json` and `.md` (latency). Generator
`mistralai/mistral-small-2603`, provider Mistral only; judge `google/gemini-3.1-flash-lite`;
temperature 0; reranker int8; prompt hash `8e1f6abbdabf`.

| Measure | Result | Target |
| :--- | :--- | :--- |
| Faithfulness (28 answered) | 0.869 (policy compliance 0.938, register 0.929, factual 0.904, logs 0.600) | >= 0.85: met on dev |
| Answer Relevance (28 answered) | 0.774 (logs 0.395) | >= 0.80: not met |
| Correct refusals (out-of-corpus) | 4/4 (3 by the score threshold, 1 by the model) | >= 90 % (4 questions only) |
| False refusals (questions with evidence) | 0/28 | |
| Answers with at least one citation | 27/28 | |
| Cost of the run | $0.05181 (generator $0.00036, judge $0.05145; 80 calls read from the response cache) | |

Latency: 10 answerable dev questions (round robin over the categories), response cache
off, every call live, laptop on mains power. Hardware: Intel Core i7-11370H, 4 cores /
8 threads, CPU only, 4 torch threads, reranker int8.

| Stage | Median | P95 | Target |
| :--- | ---: | ---: | :--- |
| Embedding of the question | 375 ms | 547 ms | |
| Search, dense + sparse + RRF + pool | 54 ms | 83 ms | |
| Reranking, 20 chunks | 16.0 s | 19.4 s | |
| Generation (streamed, full answer) | 1.4 s | 2.0 s | |
| Time to first token | 17.0 s | 20.7 s | < 800 ms: not met |
| Total per question | 17.9 s | 21.5 s | < 3.5 s: not met |

Reranking on CPU is about 93 % of the time to first token (median per question). Incident-log questions remain
the weakest: the policy and RTS article they need are not named in the question, so the
model cites articles absent from its sources (e.g. "RTS 2025/301, Art. 3(1)").
