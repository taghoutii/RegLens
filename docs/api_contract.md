# RegLens API contract (v1)

Base path: `/api/v1`. Models: `src/reglens/api/schemas.py` (Pydantic v2, `strict=True`,
`extra="forbid"`). Interactive documentation: `/docs` (Swagger).

## POST /api/v1/ask

Request body (JSON):

| Field | Type | Rule |
| :--- | :--- | :--- |
| `question` | string | 3 to 1,000 characters after trimming spaces |
| `language` | `"en"` or `"fr"` | required; the language of the answer and of the sources |

Any other field, a wrong type (for example a number as `question`), a missing `language` or
an out-of-range length gets `422 Unprocessable Entity`, and the question is not processed.

Response: `200`, `Content-Type: text/event-stream`. Each event is two lines, then a blank
line:

```
event: <name>
data: <one JSON object>
```

Events, in this order:

| Event | Data | When |
| :--- | :--- | :--- |
| `status` | `{"stage": "retrieve"}` then `{"stage": "generate"}` | a stage starts: `retrieve` = search, reranking and source choice; `generate` = the LLM call and the grounding check |
| `sources` | `{"sources": [{"label", "id", "title", "ref"}]}` | once, after the answer has been checked: the sources the generator read (S1 to S5) |
| `answer` | `{"text": "..."}` | one or more chunks of the checked answer; joined, they give the whole answer |
| `done` | `{"refused_by", "grounded", "latency_ms"}` | last event of a successful stream |
| `error` | `{"message": "..."}` | replaces the rest at any point; the stream ends after it |

Source fields: `label` (`S1`…`S5`, as cited in the answer), `id` (parent unit, for example
`dora#art-19`, `incident_log#INC-0010`), `title` (`DORA, Art. 19`), `ref` (the act and
article for a regulation, the record id for an incident or a provider, the policy and
section for a policy: `DORA, Art. 19`, `INC-0010`, `PRV-003`, `POL-005, section 3`).

`done` fields:

| Field | Values |
| :--- | :--- |
| `refused_by` | `null` (answered), `"model"` (the generator refused), `"guard"` (the grounding check replaced an answer that stated something its sources do not contain) |
| `grounded` | `true` (the answer passed the grounding check), `false` (replaced by the check), `null` (the model refused: no check) |
| `latency_ms` | milliseconds per stage (`embed`, `dense`, `sparse`, `fuse`, `pool`, `rerank`, `context`, `generate`) and `total` |

A refusal is sent like an answer: the `answer` event carries the refusal sentence ("The
corpus does not allow a conclusion on this question." / "Le corpus ne permet pas de
conclure sur cette question.") and `done.refused_by` says who refused.

Nothing but `status` is sent before the full answer has been generated and checked
(verify, then stream). A question that takes longer than `API_TIMEOUT_SECONDS` (120 s by
default) ends with an `error` event.

Error messages:

| Message | Cause |
| :--- | :--- |
| `No answer within <n> s. Try again later.` | time limit reached |
| `The language model could not be reached.` | the LLM call failed after its retries |
| `The service has reached its spending limit.` | the LLM budget of the server process is spent |
| `Internal error.` | any other failure (details only in the server log) |

The examples below show the format; their texts and timings are illustrative.

### Example: an answer

```
event: status
data: {"stage":"retrieve"}

event: status
data: {"stage":"generate"}

event: sources
data: {"sources":[{"label":"S1","id":"dora#art-19","title":"DORA, Art. 19","ref":"DORA, Art. 19"}]}

event: answer
data: {"text":"The initial notification is due within 4 hours of classification "}

event: answer
data: {"text":"and no later than 24 hours after detection [S1]."}

event: done
data: {"refused_by":null,"grounded":true,"latency_ms":{"embed":610.2,"rerank":15800.4,"generate":900.1,"total":17650.3}}
```

### Example: a refusal

```
event: status
data: {"stage":"retrieve"}

event: status
data: {"stage":"generate"}

event: sources
data: {"sources":[{"label":"S1","id":"mica#art-36","title":"MiCA, Art. 36","ref":"MiCA, Art. 36"}]}

event: answer
data: {"text":"The corpus does not allow a conclusion on this question."}

event: done
data: {"refused_by":"model","grounded":null,"latency_ms":{"total":17012.8}}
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

## GET /api/v1/health

`200` with `{"qdrant": true, "models": true}` when the Qdrant collection answers and the
models are loaded; otherwise `503` with the same fields, the failing one `false`.
