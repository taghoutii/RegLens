# RegLens API contract (v1)

Base path: `/api/v1`. Models: `src/reglens/api/schemas.py` (Pydantic v2, `strict=True`,
`extra="forbid"`). Interactive documentation: `/docs` (Swagger).

## POST /api/v1/ask

Request body (JSON):

| Field | Type | Rule |
| :--- | :--- | :--- |
| `question` | string | 3 to 1,000 characters after trimming spaces |
| `language` | `"en"` or `"fr"` | required; the language of the question: used for masking, the refusal sentence and the preferred language of the sources (the answer follows the language of the question) |
| `history` | array of turns | optional, `[]` by default: the earlier turns of the conversation, **oldest first**, at most 4. The question being asked is never one of them. |

A turn is `{"question": string, "answer": string}`: `question` 3 to 1,000 characters,
`answer` 1 to 4,000, both after trimming spaces, no other field.

Any other field, a wrong type (for example a number as `question`), a missing `language`,
an out-of-range length or a fifth turn gets `422 Unprocessable Entity`, and the question is
not processed.

Response: `200`, `Content-Type: text/event-stream`. Each event is two lines, then a blank
line:

```
event: <name>
data: <one JSON object>
```

Events, in this order:

| Event | Data | When |
| :--- | :--- | :--- |
| `status` | `{"stage": "retrieve"}` then `{"stage": "generate"}` | a stage starts: `retrieve` = question masking, cache lookup, search, reranking and source choice; `generate` = the LLM call, the output PII guard and the grounding check (not sent on a cache hit) |
| `sources` | `{"sources": [{"label", "id", "title", "ref", "text", "excerpt"}]}` | once, after the answer has been checked: the sources the generator read (S1 to S5) |
| `answer` | `{"text": "..."}` | one or more chunks of the checked answer; joined, they give the whole answer |
| `done` | `{"refused_by", "grounded", "pii_masked", "cache", "latency_ms"}` | last event of a successful stream |
| `error` | `{"message": "..."}` | replaces the rest at any point; the stream ends after it |

Source fields: `label` (`S1`…`S5`, as cited in the answer), `id` (parent unit, for example
`dora#art-19`, `incident_log#INC-0010`), `title` (`DORA, Art. 19`), `ref` (the act and
article for a regulation, the record id for an incident or a provider, the policy and
section for a policy: `DORA, Art. 19`, `INC-0010`, `PRV-003`, `POL-005, section 3`),
`text` (the passage exactly as the generator read it, personal data masked as in the
corpus; for articles, annexes and policy sections the first line is a context line:
`DORA — Article 19 — <article title>`), `excerpt` (`true` when the passage is only part of
its unit; its `title` then ends with ` (excerpt)`).

`done` fields:

| Field | Values |
| :--- | :--- |
| `refused_by` | `null` (answered), `"model"` (the generator refused), `"guard"` (the grounding check replaced an answer that stated something its sources do not contain) |
| `grounded` | `true` (the answer passed the grounding check), `false` (replaced by the check), `null` (the model refused: no check) |
| `pii_masked` | personal data masked in the answer by the output guard, as spans per entity type (`{"PERSON": 1}`; types `PERSON`, `EMAIL_ADDRESS`, `PHONE_NUMBER`, `IBAN_CODE`, `API_KEY`); `{}` when nothing was masked or the answer is a refusal |
| `cache` | `"hit"` (the stored answer of the same earlier question, sent again without search or LLM call), `"miss"` (answered by the pipeline, then stored), `"off"` (no cache for this question: turned off, Redis unreachable, personal data masked in the question, or `history` sent) |
| `latency_ms` | milliseconds per stage (`mask`, `mask_history`, `rewrite`, `cache_lookup`, `embed`, `dense`, `sparse`, `fuse`, `pool`, `rerank`, `context`, `pii_guard`, `generate`, `cache_store`) and `total`; `generate` includes `pii_guard` and the grounding check; a stage that did not run is absent (a hit has `mask`, `cache_lookup` and `total`) |

Personal data: the question is masked (Presidio, the same recognizers as the corpus) before
retrieval and the LLM, and only the masked question is traced or logged. The answer is
checked the same way before it is sent; each span found is replaced by its type in angle
brackets (`<PERSON>`, `<EMAIL_ADDRESS>`) and the answer is still sent, with the counts in
`pii_masked`.

Conversations: a follow-up such as "and the deadlines?" does not say what it is about, so
retrieval cannot find its subject. With `history` the server rewrites the question into one
that stands on its own (one extra call to the generator) and searches with that; the answer
is still written from the question as it was asked, with the earlier turns before it, so
the wording the person typed is what the model answers. The rewrite is used for retrieval
and source choice only, is never sent to the client, and a failed or unusable rewrite falls
back to the question as asked, so a conversation always answers. Earlier questions and
answers are masked exactly like the question before anything reads them. Send back the
`answer` text as received; a refusal or an error is better left out, since it carries
nothing a follow-up can refer to. Measured on 26 follow-up questions, the rewrite raises
source recall from 0.542 to 0.667 (`results/EXPERIMENTS.md`, "Follow-up questions").

Answer cache (exact match): an answer (or a refusal) is reused only for the same question
in the same language. Differences in case, spacing, punctuation and the writing of
"Art." / "Article" are ignored; any other wording is a different question. The answer is
reused only while the prompt, the model, the pipeline settings and the corpus are
unchanged (entries expire after 24 hours by default). The lookup runs right after
masking, so a hit does not wait for a question being processed.
A hit sends the stored `sources` (passages included), answer, `refused_by`, `grounded` and
`pii_masked` again. A question in which personal data was masked is never cached. If the
cache is unavailable, questions are answered without it.

A refusal is sent like an answer: the `answer` event carries the refusal sentence ("The
corpus does not allow a conclusion on this question." / "Le corpus ne permet pas de
conclure sur cette question.") and `done.refused_by` says who refused.

Nothing but `status` is sent before the full answer has been generated and checked by
the output PII guard and the grounding check (verify, then stream). A question that takes
longer than `API_TIMEOUT_SECONDS` (120 s by default) ends with an `error` event.

Error messages:

| Message | Cause |
| :--- | :--- |
| `No answer within <n> s. Try again later.` | time limit reached |
| `The language model could not be reached.` | the LLM call failed after its retries |
| `The service has reached its spending limit.` | the day's LLM spend cap (`LLM_DAILY_CAP_USD`, counted in Redis, resets at midnight UTC) or the server process's own budget is spent |
| `Internal error.` | any other failure (details only in the server log) |

The examples below show the format; their texts are illustrative, their timings typical of
the development laptop CPU (`results/2026-12-26_api_latency_dev.json`).

### Example: a follow-up request

```json
{
  "question": "And when must the data subject be told?",
  "language": "en",
  "history": [
    {
      "question": "What must a controller do when a personal data breach occurs?",
      "answer": "The controller must notify the supervisory authority without undue delay [S1]..."
    }
  ]
}
```

The stream is the same as for any other question, with `"cache":"off"` in `done` and
`mask_history` and `rewrite` among the `latency_ms` stages.

### Example: an answer

```
event: status
data: {"stage":"retrieve"}

event: status
data: {"stage":"generate"}

event: sources
data: {"sources":[{"label":"S1","id":"dora#art-19","title":"DORA, Art. 19","ref":"DORA, Art. 19","text":"DORA — Article 19 — Reporting of major ICT-related incidents...","excerpt":false}]}

event: answer
data: {"text":"The initial notification is due within 4 hours of classification "}

event: answer
data: {"text":"and no later than 24 hours after detection [S1]."}

event: done
data: {"refused_by":null,"grounded":true,"pii_masked":{},"cache":"miss","latency_ms":{"mask":8.6,"cache_lookup":1.5,"embed":344.8,"dense":6.5,"sparse":16.7,"fuse":0.1,"pool":46.0,"rerank":15098.6,"context":66.4,"pii_guard":25.8,"generate":1527.2,"cache_store":1.5,"total":17119.0}}
```

### Example: a refusal

```
event: status
data: {"stage":"retrieve"}

event: status
data: {"stage":"generate"}

event: sources
data: {"sources":[{"label":"S1","id":"mica#art-36","title":"MiCA, Art. 36","ref":"MiCA, Art. 36","text":"MiCA — Article 36 — ...","excerpt":false}]}

event: answer
data: {"text":"The corpus does not allow a conclusion on this question."}

event: done
data: {"refused_by":"model","grounded":null,"pii_masked":{},"cache":"miss","latency_ms":{"mask":11.6,"cache_lookup":1.5,"embed":329.7,"dense":11.8,"sparse":30.6,"fuse":0.1,"pool":30.2,"rerank":15615.6,"context":82.9,"generate":759.9,"cache_store":1.5,"total":16876.6}}
```

### Example: a cache hit

```
event: status
data: {"stage":"retrieve"}

event: sources
data: {"sources":[{"label":"S1","id":"dora#art-19","title":"DORA, Art. 19","ref":"DORA, Art. 19","text":"DORA — Article 19 — Reporting of major ICT-related incidents...","excerpt":false}]}

event: answer
data: {"text":"The initial notification is due within 4 hours of classification "}

event: answer
data: {"text":"and no later than 24 hours after detection [S1]."}

event: done
data: {"refused_by":null,"grounded":true,"pii_masked":{},"cache":"hit","latency_ms":{"mask":8.8,"cache_lookup":1.5,"total":10.8}}
```

### Example: an error

```
event: status
data: {"stage":"retrieve"}

event: status
data: {"stage":"generate"}

event: error
data: {"message":"The language model could not be reached."}
```

## Calls from a browser

Only the origins listed in `API_ALLOWED_ORIGINS` may call the API from a browser (CORS;
default: `http://localhost:3000` and `http://127.0.0.1:3000`, the web interface in
development).

## GET /api/v1/health

`200` with `{"qdrant": true, "models": true, "cache": true}` when the Qdrant collection
answers and the models are loaded; otherwise `503` with the same fields, the failing one
`false`. `cache` is for information only (Redis answers and the cache is on): `false`
never turns the status into a 503, since questions are then answered without the cache.
