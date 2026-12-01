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

Reference answers contain only what the question asks, as stated in the evidence article
or record, and nothing the question did not ask for. The 16 factual references (first
written by Ragas) were rewritten under this rule from the question and the evidence
article only; the earlier texts are kept in `reference_history`. An answer counts as
correct only when every point of its reference is covered and none is contradicted.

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

**Goal:** correctness, quality and refusals of the full pipeline on the 32 dev questions:
hybrid search -> rerank pool of 20 (pinned ids, general and regulation-only hits) ->
refusal if the best reranker score is below 0.2 -> 5 sources, at most 2 per document, at
least 1 regulation, and the record or policy of any id written in the question -> parent
expansion (<= 1,500 tokens of source text; the header line of each source is not counted)
-> cited answer.
Incident questions: each incident chunk carries the durations computed from its timestamps
(detection -> classification -> notification, in hours). When the question names an
incident, the rule for its classification (major: RTS 2025/301 Art. 5; non-major: DORA
Art. 19) and the reporting section of its unit's incident policy join the sources, found by
metadata (unit code, policy topic), not by search; these forced sources are budgeted first,
and other incidents are left out of the sources.
Parent expansion: a parent's chunks are joined without the text they repeat at semantic
cuts; in rank order a source takes its whole parent if it fits, otherwise the chunk of its
hit, otherwise it is skipped, with the pinned records and the required regulation always
keeping a place; the tokens left then grow each excerpt one neighbouring chunk at a time,
and an excerpt is marked "(excerpt)" in its header.
**Files:** `2026-12-01_generation_dev.json` and `.md` (answers, Faithfulness, Answer
Relevance, refusals), `2026-12-01_correctness_dev.json` and `.md` (verdicts, key facts,
answer correctness, citations), `2026-11-30_latency_dev.json` and `.md` (latency).
Generator `mistralai/mistral-small-2603`, provider Mistral only; judge
`google/gemini-3.1-flash-lite`; temperature 0; reranker int8; prompt hash `8e1f6abbdabf`.

How each measure is computed:
- Verdict accuracy: the judge extracts the conclusion of the answer, one label per scope
  (e.g. DORA and the unit's policy), choosing only among the labels of the expected
  verdict's family plus CANNOT_CONCLUDE; a question matches when every scope matches. A
  refused answer counts as REFUSAL.
- Key-fact accuracy, in code: dates, times, ids and numbers with units the answer must
  state, after normalising EN and FR formats; each fact accepts alternative forms.
- Answer correctness (factual questions): the judge splits the reference answer into key
  points and marks each covered, contradicted or missing; correct = every point covered
  and none contradicted.
- Faithfulness and Answer Relevance: Ragas with the judge, on answered questions only;
  the judge reads each source exactly as the generator did.
- Citation accuracy, in code: each act + article named in a sentence must be the act and
  article in the header of a source cited in that sentence (a sentence ending with ":"
  takes the citations of the list that follows; references quoted in parentheses from the
  cited source are not checked).
- A refusal is an answer that is exactly the refusal sentence.

Every score per category with its n; macro = categories weighted equally.

| Measure | Per category | Overall | Macro | Target |
| :--- | :--- | ---: | ---: | :--- |
| Verdict accuracy (n = 13) | policy compliance 4/4, out of corpus 4/4, register 2/2, logs 2/3 | 12/13 | 0.917 | |
| Key-fact accuracy (31 facts, 9 questions) | policy compliance 10/11, logs 9/10, register 8/10 | 27/31 | 0.870 | |
| Answer correctness (factual, n = 16) | 15/16 (0.95 of reference points covered on average) | 15/16 | 0.938 | |
| Faithfulness (n = 28) | logs 0.969 (4), policy compliance 0.938 (4), factual 0.903 (16), register 0.854 (4) | 0.910 | 0.916 | >= 0.85: met on dev |
| Answer Relevance (n = 28) | register 0.909 (4), logs 0.861 (4), factual 0.834 (16), policy compliance 0.784 (4) | 0.842 | 0.847 | >= 0.80: met on dev |
| Citation accuracy (20 act + article mentions) | factual 12/13, logs 2/3, policy compliance 2/4 | 16/20 | 0.697 | |
| Correct refusals (out of corpus) | 4/4 (3 by the score threshold, 1 by the model) | 4/4 | | >= 90 % (4 questions only) |
| False refusals (questions with evidence) | | 0/28 | | |

Effect of the parent-expansion fix (chunk overlap removed, excerpt windows), measured on
the 21 questions whose sources changed (the 11 others keep identical prompts):

| Measure | Before | After |
| :--- | ---: | ---: |
| Verdict accuracy | 11/13 | 11/13 |
| Key-fact accuracy | 23/31 | 24/31 |
| Answer correctness (factual) | 15/16 | 15/16 |
| Faithfulness (overall / macro) | 0.869 / 0.843 | 0.848 / 0.808 |
| Answer Relevance (overall / macro) | 0.774 / 0.729 | 0.844 / 0.852 |
| Citation accuracy | 15/21 | 16/21 |

After that fix, the higher Answer Relevance on the incident-log questions (0.395 -> 0.871)
came from answers that stated a conclusion, not from better ones (dev-log-02 concluded a
wrong ON_TIME; dev-log-01 attributed a 4-hour limit to DORA Art. 11). Cost: answers
$0.06501 (21 questions run, 11 reused), correctness $0.01236.

Effect of the incident fixes (computed durations, linked rule and policy section, forced
sources budgeted first, other incidents left out), measured on the 5 questions whose
sources changed (the 4 incident-log questions, and dev-reg-01 whose candidate ranks moved
with the re-indexed incident vectors):

| Measure | Before | After |
| :--- | ---: | ---: |
| Verdict accuracy (logs) | 11/13 (1/3) | 12/13 (2/3) |
| Key-fact accuracy (logs) | 24/31 (6/10) | 27/31 (9/10) |
| Faithfulness (overall / macro; logs) | 0.848 / 0.808; 0.524 | 0.910 / 0.916; 0.969 |
| Answer Relevance (overall / macro; logs) | 0.844 / 0.852; 0.871 | 0.842 / 0.847; 0.861 |
| Citation accuracy | 16/21 | 16/20 |

dev-log-01 now concludes on both scopes (on time under DORA, late under the unit's 2-hour
policy); dev-log-03 cites DORA Art. 19 from its sources; dev-log-04 gives the right
classification time. dev-log-02 still concludes ON_TIME: it applies only the 24-hours-
from-detection limit of RTS 2025/301 Art. 5 and not the 4 hours from classification (6.93 h
here, written in the incident's durations line). Cost: answers $0.0172 (5 questions run,
27 reused), correctness $0.00151.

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

Reranking on CPU is about 93 % of the time to first token (median per question).

### Judge agreement

**Goal:** how far the judge's scores can be trusted, against labels on the 28 answered dev
questions.
**File:** `2026-12-01_agreement_dev.json` and `.md` (labels in
`data/golden_set/human_labels_dev.csv`). The judge figures it used came from the answer
and correctness files as they were before the parent-expansion fix; those files have since
been replaced, and the agreement file keeps the compared answers in its disagreement list.

Labels were drafted by a second language model (a different model family from the judge)
and reviewed by the project owner. Agreement therefore compares the judge with reviewed
model labels, not with independent human annotation. It was computed on the answers
before the parent-expansion fix (chunk overlap removed, excerpt windows).

| Comparison | n | Agree | Raw agreement | Cohen's kappa |
| :--- | ---: | ---: | ---: | ---: |
| Faithful (Faithfulness >= 0.8, threshold fixed before labelling) | 28 | 25/28 | 0.893 | 0.727 |
| Correct (factual questions, every reference point covered) | 16 | 16/16 | 1.000 | 1.000 |
| Verdict (one item per scope) | 10 | 10/10 | 1.000 | 1.000 |

The 3 disagreements, all on Faithfulness:

| Question | Label | Judge | Judge's reason |
| :--- | :---: | :---: | :--- |
| dev-fac-13 | 1 | 0 (0.4) | The answer's thresholds were rewritten as "a major incident occurs if..." and judged unsupported, since one threshold alone does not make an incident major; the answer does not claim that. |
| dev-pc-01 | 1 | 0 (0.75) | "Not compliant" judged an inference beyond the sources, although the rule (at most 5 attempts) and the policy (10) are both quoted and the conclusion follows from them. |
| dev-log-02 | 0 | 1 (0.8) | One statement unsupported: the answer says DORA Art. 20 defines the deadlines, while the source only says they are set in accordance with it; 0.8 is counted as faithful. |
