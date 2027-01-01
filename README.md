# RegLens

Cited answers on EU financial regulation for fintech compliance teams.

RegLens answers compliance questions from a payment or e-money fintech by searching EU regulations and the company's internal records. Every claim cites its exact source (document, article, section, record), and the system refuses when the corpus does not support an answer.

## What it can answer
- **Regulation:** "What must an initial notification of a major ICT incident contain?"
- **Policy compliance:** "Does the safeguarding policy of the Payments unit meet the PSD2 and EMD2 deadlines?"
- **Incident deadlines:** "Was INC-0010 reported on time, under DORA and under the unit's own policy?"
- **Incident reportability:** "Did INC-0001 have to be reported?"
- **ICT providers:** "Does Corelink Banking Systems have an exit plan for the function it supports?"
- **Payment obligations:** "After how many failed authentication attempts must access be blocked?"
- **Follow-ups:** "And when must the data subject be told?" after a question on breach notification
- **Refusal:** "What were ING's capital ratios in 2025?" (not in the corpus)

## Architecture
```
Ingestion   sources ─► parse (EUR-Lex HTML, Markdown, JSONL, CSV) ─► mask PII (Presidio)
            ─► chunk (structure + semantic) ─► embed (bge-m3, dense + sparse) ─► Qdrant

Question    hybrid search in Qdrant (dense + sparse, RRF) ─► cross-encoder reranking
            ─► sources (with cited articles) ─► LLM answer with citations, or refusal
            ─► grounding check
            (each step traced in Langfuse during a replay, when its keys are set)

API         POST /api/v1/ask ─► mask PII in the question (Presidio) ─► exact-match
            cache (Redis): a hit returns the stored answer ─► otherwise the question pipeline
            ─► mask PII in the answer ─► store in the cache ─► server-sent events:
            status, then sources, the checked answer and done (or error); traced in
            Langfuse

Interface   Next.js, in the browser ─► POST /api/v1/ask ─► progress, then the answer with
            clickable citations next to its source passages, a refusal or an error

Planned     asynchronous ingestion (Redis Streams)
```

How a question is answered:
- **Search:** dense and sparse hits fused with RRF; a pool of 20 (general hits, regulation-only hits, records whose id is in the question) reranked by the cross-encoder.
- **Sources:** 5 parent units, at most 2 per document, at least 1 regulation when the 20 reranked candidates hold one; an incident named in the question also brings the rule for its classification and its unit's reporting policy section; the article cited by the top source that is most similar to the question is added as well.
- **Parent expansion:** each source becomes its whole article or section when it fits the 1,500-token budget, otherwise an excerpt.
- **Prompt:** answer only from the numbered sources, cite every factual sentence, check each condition of a rule separately, and answer in the question's language.
- **Refusal:** when no source is relevant, the model replies with a fixed refusal sentence; no reranker score threshold is used.
- **Grounding check:** an answer that states an article, a date, a percentage or a number with a unit that none of its sources contains is replaced by the refusal sentence.
- **Answer cache (API):** exact match. A stored answer is reused only for the same question in the same language (case, spacing, punctuation and "Art." / "Article" ignored), under the same prompt, model, settings and corpus; entries expire after 24 hours. Semantic matching (a similarity threshold on bge-m3 vectors) was evaluated and rejected: one word changed in a long question barely moves its vector. Questions with masked personal data are not cached; without Redis the API answers without the cache.

## Corpus
Listed in [`data/sources.yaml`](data/sources.yaml); raw files are not committed.

| Type | Content |
| :--- | :--- |
| EU regulations (EN + FR) | DORA and its technical standards (RTS 2024/1772, RTS 2025/301, RTS 2024/1774, ITS 2024/2956), PSD2 and the SCA standard (RTS 2018/389), the E-Money Directive, GDPR, AMLR, MiCA, the AI Act |
| Internal records (synthetic) | Policies (EN + FR), ICT incident log, register of ICT providers, generated with fake personal data |

## Tech stack
FastAPI · Pydantic v2 · Presidio · BAAI/bge-m3 · Qdrant · BAAI/bge-reranker-v2-m3 · Mistral (through OpenRouter) · Redis 8 (answer cache) · Ragas · Langfuse (Cloud, EU) · Next.js, React, TypeScript · Docker Compose · GitHub Actions

## Getting started (Windows, PowerShell)
Requirements: Python 3.11, Docker Desktop, Node.js 22.13 or later (web interface).

```powershell
Copy-Item .env.example .env
docker compose up -d                      # Qdrant, Redis
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu   # bge-m3 runs on CPU
pip install -e ".[dev,models]"            # "models": spaCy NER models for PII masking
pytest -m "not integration"
```

## Building the corpus
```powershell
python scripts/build_corpus.py            # download -> generate -> parse + mask -> chunk
python scripts/build_corpus.py --dry-run  # show which stages would run
python scripts/build_corpus.py --from parse
python scripts/chunk_corpus.py --strategies recursive   # the recursive comparison baseline
```

| Stage | Output |
| :--- | :--- |
| download | `data/raw/regulations/` |
| generate | synthetic records in `data/raw/`, answer key in `data/ground_truth/` (never indexed) |
| parse + mask | `data/processed/parsed/` |
| chunk | `data/processed/chunks/structure_semantic/`; the recursive baseline in `recursive/` |

## Indexing and evaluation
```powershell
python scripts/index_corpus.py --sample 300   # time a sample and estimate the full run
python scripts/index_corpus.py                # embed the main strategy and load it into Qdrant
python scripts/index_corpus.py --strategy recursive   # a baseline, in reglens_recursive

python scripts/eval_retrieval.py              # Recall@k and MRR on the dev golden set
python scripts/eval_retrieval.py --strategy recursive   # the same on the recursive baseline
python scripts/eval_retrieval.py --pool 10    # rerank pool of 10 instead of 20
python scripts/eval_retrieval.py --sparse-only   # lexical baseline: bge-m3 sparse search alone
python scripts/eval_generation.py --pilot 5   # 5 answers, then a cost estimate (paid calls)
python scripts/eval_generation.py             # answers and Ragas scores on the dev golden set
python scripts/eval_generation.py --verify results/<date>_generation_dev.json   # no LLM call:
                                              # does an answers file match the current pipeline?
python scripts/eval_generation.py --tag packing  # a pipeline variant: results/ablations/
                                              # <date>_generation_dev_packing.json
python scripts/eval_correctness.py            # verdicts, key facts, correctness, citations,
                                              # source recall (judge calls, paid)
# every eval script takes --split test for the test golden set (default: dev)
python scripts/eval_generation.py --upload-dataset    # golden questions -> Langfuse dataset reglens-dev
python scripts/eval_generation.py --langfuse --check  # stored answers replayed from the cache
                                              # (no paid call) as a Langfuse experiment run

python scripts/generate_golden_candidates.py --pilot 5   # Ragas question drafts for the golden
                                              # set, then a cost estimate (paid calls)

python scripts/measure/measure_pii.py        # PII masking recall and false positives (corpus)
python scripts/measure/measure_pii_guard.py  # the API's masking on the golden questions and answers
python scripts/measure/cache_threshold.py    # semantic matching sweep on the dev cache pairs
                                              # (--split test: held-out check; no LLM call)
python scripts/measure/measure_cache_hit.py  # a cache hit through the API (needs Redis)
python scripts/measure/measure_api_latency.py  # live latency through a running API server
                                              # (paid calls; server settings in the script)
```
Each chunk (context line + text) gets a bge-m3 dense and sparse vector; the collection `reglens_structure_semantic` holds both as named vectors, with the chunk metadata as payload. A full indexing run takes over two hours on CPU. The answer evaluation calls models through OpenRouter (`OPENROUTER_API_KEY` in `.env`) with a per-run budget limit.

Tracing is off by default. Set `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_HOST` in `.env` to turn it on for Langfuse replays (`eval_generation.py --langfuse`) and for API questions (`API_TRACING=false` keeps the API untraced); other evaluation runs are never traced. Each question becomes one trace with the retrieval steps, the chosen sources (ids and titles, not their text), the generator call (model, tokens, cost, cache hit) and the grounding check, scored with `refused_by` and `grounded`.

## API
The API answers one question at a time as server-sent events; the contract is in [`docs/api_contract.md`](docs/api_contract.md). It loads bge-m3, the reranker and the spaCy models of the PII masker at startup and answers once they are loaded (`/api/v1/health` then returns 200; a first run also downloads them); it needs Qdrant (`docker compose up -d`) and `OPENROUTER_API_KEY`; Redis is optional (exact-match answer cache; `CACHE_ENABLED=false` turns it off). The question is masked before retrieval and the LLM, and personal data found in the answer is masked before it is sent (counted in `done.pii_masked`). `done.cache` says whether the answer came from the cache (`hit`), was computed and stored (`miss`) or did not use it (`off`). A request may carry `history`, the earlier turns of the conversation (at most 4, oldest first): the follow-up is then rewritten into a question that stands on its own and searched with that, while the answer is still written from the question as asked; such a request is never cached, since the cache key is built from the question alone. With the Langfuse keys set, each question is traced with its masked text only, with a `cache_hit` score.

```powershell
uvicorn reglens.api.app:app --port 8000      # Swagger: http://127.0.0.1:8000/docs
```
From a second PowerShell window (`curl.exe`, not the `curl` alias). Windows PowerShell 5.1 pipes text to programs as ASCII by default, which turns accented letters into `?`; the first line switches the pipe to UTF-8:
```powershell
$OutputEncoding = New-Object System.Text.UTF8Encoding $false
curl.exe http://127.0.0.1:8000/api/v1/health
'{"question": "Quel est le délai de notification initiale d''un incident majeur ?", "language": "fr"}' |
  curl.exe -N -X POST http://127.0.0.1:8000/api/v1/ask -H "Content-Type: application/json" --data-binary "@-"
```
Without curl (the events are shown at the end, not as they arrive):
```powershell
$body = '{"question": "When must a major ICT incident be notified?", "language": "en"}'
(Invoke-WebRequest -UseBasicParsing -Method Post -Uri http://127.0.0.1:8000/api/v1/ask `
  -ContentType "application/json; charset=utf-8" -Body ([System.Text.Encoding]::UTF8.GetBytes($body))).Content
```
A follow-up sends the turns before it:
```powershell
$body = '{"question": "And when must the data subject be told?", "language": "en",
  "history": [{"question": "What must a controller do when a personal data breach occurs?",
               "answer": "The controller must notify the supervisory authority [S1]..."}]}'
```
The answer arrives after the PII and grounding checks, as `status`, `sources`, `answer` and `done` events (or `error`); on CPU a question takes about 17 s (P95 about 20 s), mostly reranking; a cache hit skips the search and the LLM. A follow-up adds about 1 s for the rewrite call (about $0.000046).

## Web interface
With the API running, from `frontend/` (the first command only once; the fonts are downloaded at build time):
```powershell
npm ci
npm run dev                                  # http://localhost:3000
```
`npm run build` then `npm start` runs the production build. Checks: `npm run lint`, `npm run typecheck`, `npm test`.

The browser calls the API directly at `http://127.0.0.1:8000`; `NEXT_PUBLIC_API_URL` in `frontend/.env.local` changes the address, and `API_ALLOWED_ORIGINS` in the root `.env` lists the origins the API accepts. The EN / FR switch sets the language of the interface and the preferred language of the sources; the answer follows the language of the question. Questions and answers stay in the page's memory: a reload clears them.

Asking again after an answer continues the conversation: the earlier turns are shown above the current one and sent with the question, so a follow-up that names no subject ("And when must the data subject be told?") is understood. "New conversation" in the header clears the thread. Only answers become history, not refusals or errors, and the last 4 turns are sent.

## Running in Docker
Both images are built for a demo machine with no model downloads: the API image bakes in the 14 model files the pipeline loads (4.59 GB) and runs with `HF_HUB_OFFLINE=1`, so it starts without network. It carries about 7.4 GB (4.58 GB weights, 2.61 GB virtual environment); `docker images` reports more because it counts the compressed layer and the unpacked snapshot separately.

Build the weights as their own build first. BuildKit builds the stages in parallel, so a failure in the `builder` stage cancels the weights download, and a cancelled layer is not cached:
```powershell
docker build --target weights -t reglens-weights .    # ~25 min on a slow link, once
docker build -t reglens-api .
```
Start Qdrant and Redis (`docker compose up -d`), then run the API on their network. `.env` points `QDRANT_URL` and `REDIS_URL` at `127.0.0.1`, which inside a container means the container itself, so both are overridden here; `-e` wins over `--env-file`:
```powershell
docker run --rm --name reglens-api `
  --network reglens_default `
  -p 8001:8000 `
  --env-file .env `
  -e QDRANT_URL=http://qdrant:6333 `
  -e REDIS_URL=redis://redis:6379/0 `
  -e CORPUS_VERSION=local-6886 `
  reglens-api
```
It reports healthy in about a minute, after loading the models, and answers a question in about 18 s. `CORPUS_VERSION` matters: the answer cache versions its keys by hashing the chunk files, which are not in the image, and without it the cache turns itself off (`cache off: corpus version unknown` in the log). Give it a value that changes whenever the indexed corpus changes. Host port 8001 because Windows IP Helper holds 8000 on the development machine; `-p 8000:8000` is fine elsewhere.

The front is built from `frontend/`, which is its own build context. `NEXT_PUBLIC_API_URL` is a **build** argument: Next inlines every `NEXT_PUBLIC_*` value into the JavaScript it sends to the browser, so `docker run -e` cannot change it afterwards. Point it at the address the browser will use, not at a Docker service name — the requests come from the user's machine. This build needs network for the fonts:
```powershell
cd frontend
docker build --build-arg NEXT_PUBLIC_API_URL=http://127.0.0.1:8001 -t reglens-front .
docker run --rm --name reglens-front -p 3000:3000 reglens-front
```
Both images run as a non-root user and declare a healthcheck.

### The whole stack
`docker-compose.prod.yml` runs all four services. Qdrant and Redis sit on an `internal` network with no published ports: nothing outside the stack reaches them, and they have no route out either. The API joins that network and a second one, because it must also reach OpenRouter; only the API and the web interface publish a port.

Build the weights stage first, for the reason above, then the stack:
```powershell
docker build --target weights -t reglens-weights .
docker compose -f docker-compose.prod.yml build
docker compose -f docker-compose.prod.yml up -d
```
`.env` next to the file must set `OPENROUTER_API_KEY` and `CORPUS_VERSION`; the stack refuses to start without them rather than coming up with the cache silently off. `PUBLIC_API_URL` is the address the **browser** uses and is baked into the web image at build time, so it is a rebuild to change, not a restart.

The Qdrant volume has to already hold the collection. On a machine where the corpus was indexed in development there is nothing to do: the file names the same Compose project as `docker-compose.yml`, so the two **swap** — this stack replaces the development Qdrant and Redis containers and inherits their volumes, and `docker compose up -d` puts them back. Both files provide the same two services, so running them at once would only make two sets of containers contend for one volume. On a fresh machine, snapshot a working collection and restore it into the volume rather than running the ingestion pipeline against this stack. The API reports healthy about four minutes after start, once the models are loaded; the interface is reachable immediately and shows "Service unavailable" until then.

## Data and results
Personal data is masked before anything derived is written. Sentence and chunk vectors are cached in `data/cache/`, so a rebuild only embeds new or changed text. Measurement scripts live in `scripts/measure/`; results are in [`results/EXPERIMENTS.md`](results/EXPERIMENTS.md).

## Repository structure
```
data/          sources.yaml, golden_set/; raw/, processed/ and ground_truth/ are kept empty
               (contents not committed); cache/ and logs/ are created at run time
docs/          project scoping, backlog and API contract
results/       evaluation results; ablations/ for baselines and alternative configurations
scripts/       build_corpus.py and one script per stage; measure/ for measurements
src/reglens/   corpus, ingestion, evaluation, retrieval, generation, api, observability
tests/
frontend/      Next.js interface: app/, components/, lib/ (API client, parsing, state, EN/FR texts), tests/
Dockerfile     API image, model weights baked in; frontend/Dockerfile builds the interface
docker-compose.yml   development Qdrant and Redis, bound to 127.0.0.1
```
