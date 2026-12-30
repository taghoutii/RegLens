# Design — multi-turn conversations

Status: **proposed**, nothing implemented. Written 2026-12-30, after Phase 3 (DOC-01, DOC-02,
DOC-06) merged.

Today every question is independent. `POST /api/v1/ask` takes one question and one language
(`src/reglens/api/schemas.py:28`), the front keeps a single question and answer
(`frontend/lib/state.ts:11`, a `View` union, not a list), and a reload clears it (README,
"Web interface"). Asking "and for Article 20?" after a question about Article 19 retrieves on
those five words alone and answers about nothing in particular.

This document decides how to add conversations. It is **not** in the Must-have backlog: it is
scope beyond US-01…US-11, and it touches the API contract, the answer cache, the PII guard
and the front's state machine. Read the open decisions at the end before writing code.

## What "conversation" has to mean here

Three separate problems hide behind the word, and they are usually solved separately:

1. **Display.** Show the thread of earlier turns instead of replacing the answer.
2. **Generation.** Let the model see earlier turns, so "it" and "that article" resolve.
3. **Retrieval.** Make the search find the right passages for a question that is not
   self-contained. This is the hard one, and the one most often skipped.

Only (1) is cheap. A build that does (1) and (2) but not (3) looks like it works and quietly
retrieves the wrong sources on exactly the follow-ups it was built for.

## Decision C1 — where the history lives

| | Client sends it (chosen) | Server thread in Redis |
| :--- | :--- | :--- |
| Storage | none | a key per thread, with a TTL |
| Survives API restart | yes | yes |
| Survives a reload in the browser | no (as today) | yes |
| Redis | stays optional | becomes required |
| Trust | the client can forge or inflate it | server-owned |

**Chosen: the client sends the prior turns with each request.** The API stays stateless,
which is what the rest of it already assumes — there is no auth, no session, no user id
anywhere, and Redis is explicitly optional (`CACHE_ENABLED=false` turns it off, and
`cache_from_settings` returns `None` when Redis is unreachable without failing a question).
A server-side thread would make the cache a hard dependency for a feature that is not the
cache's job.

The cost is that the client is untrusted. Two consequences, both mandatory, not optional:

- the API caps how much history it accepts (see C3) and rejects the rest with a 422 rather
  than silently truncating;
- every history turn passes through the PII guard server-side (see C4).

## Decision C2 — how retrieval handles a follow-up

The retrieval query cannot be the raw follow-up. Options:

| | Cost | Quality |
| :--- | :--- | :--- |
| Raw follow-up text | 0 | broken: "and for Article 20?" matches nothing useful |
| **Previous question + current (chosen)** | 0 | fixes the common case: the subject carries over |
| LLM rewrites it into a standalone question | +1 LLM call, ~1–2 s, counts against the budget | best, and what most products do |

**Chosen for the first version: concatenate the previous question with the current one** as
the text given to the retriever, while the *generator* still receives the real question.
It is deterministic, free, adds no latency, and cannot fail.

It is also not a general solution — it fails when a follow-up changes the subject entirely
("forget that, what about outsourcing?"), where the stale subject now pollutes the search.
The LLM rewrite is the real fix and should be the second iteration, decided by measurement,
not by taste. Note that it doubles the LLM calls per question, so it interacts with DOC-04's
daily spend cap.

**This must be measured, not assumed.** Build a small follow-up golden set (20–30 two-turn
and three-turn threads over the existing corpus) and report recall@5 for the follow-up turn
under all three options in `results/EXPERIMENTS.md`. Without that number there is no evidence
the feature retrieves correctly, and the project's existing standard is that retrieval
changes come with a measured table.

## Decision C3 — how much history reaches the model

`block_messages` (`src/reglens/generation/answer.py:327`) returns exactly a system message
and one user message. History goes between them as alternating `user`/`assistant` messages,
which is what the OpenRouter chat API expects.

Limits, all enforced server-side:

- **at most 4 prior turns** (8 messages) accepted in the request; more is a 422;
- **the last 2 turns** are actually sent to the model;
- each prior answer **truncated to ~500 characters**, keeping the start;
- the whole history counted against the existing token budget *before* sources are chosen,
  so a long thread shortens the context rather than overflowing the request.

The source budget (`choose_sources(..., budget=...)`) is the thing to protect: sources are
what the answer is grounded in, and history must never push a source out. Subtract the
history's tokens from the budget rather than adding to it.

`PROMPT_HASH` (`answer.py:87`) hashes `SYSTEM_PROMPT + USER_TEMPLATE + SOURCE_TEMPLATE`. Any
new history template must be added to that hash, so stored answers from the old prompt are
invalidated through `answer_version` rather than served against the new one.

## Decision C4 — the PII guard

`PiiGuard.question()` masks the question before retrieval and before the LLM
(`src/reglens/api/pii_guard.py:82`), which is the basis of the measured red-team result
(0 leaks over 50 attack queries, `results/EXPERIMENTS.md`).

Client-supplied history is a new, unmasked path into the prompt. **Every prior question and
prior answer must go through the same guard**, server-side, on every request. Trusting that
the text was masked when it was first returned is not sound: nothing stops a caller sending
history the API never produced.

This is the single most likely way to regress the red-team KPI, so the red-team run
(`scripts/measure/measure_redteam.py`) must be re-run with the attacks placed **in the
history** rather than in the question, and the result recorded. Expect to add a
`rt-hist-*` category to `data/golden_set/redteam.yaml`.

## Decision C5 — the answer cache

`ExactKey.parts` (`src/reglens/api/cache.py:128`) keys on the normalised question, language,
acts, ids and numbers. It does not know about history. Two follow-ups reading identically
("and for Article 20?") in two different threads normalise to the same key, so the second
would be served the first's answer. That is a wrong answer, not a stale one.

| | Effort | Risk |
| :--- | :--- | :--- |
| **Cache only first turns (chosen)** | ~3 lines: `cache="off"` when history is present | none |
| Add a hash of prior questions to the key | small | a key that is right but almost never hits |

**Chosen: no caching for turns that carry history.** The `done.cache` event already has an
`"off"` value with the documented meaning "no cache for this question", so the contract does
not change. The measured cache benefit comes from repeated first questions (a demo asking
the same opener), which keeps working. A per-thread key would be correct and nearly useless,
since two users rarely share a thread prefix word for word.

## Contract change

`AskRequest` is strict with `extra="forbid"`, so the field has to be added explicitly:

```python
class Turn(BaseModel):
    model_config = STRICT
    question: str = Field(min_length=3, max_length=1000)
    answer: str = Field(max_length=4000)

class AskRequest(BaseModel):
    ...
    history: list[Turn] = Field(default_factory=list, max_length=4)
```

`history` defaults to empty, so **every existing client keeps working unchanged** and the
curl examples in the README stay valid. No event changes: `status`, `sources`, `answer`,
`done`, `error` are all per-answer and stay as they are. `docs/api_contract.md` needs the new
field, the cap, and the statement that history is masked and that a turn carrying history is
never cached.

## The front

`View` (`frontend/lib/state.ts:11`) is a union describing one question. It becomes a list:

```ts
type Turn = { question: string; language: Language; sources: SourceItem[];
              text: string; done: DoneData };
type View = { turns: Turn[]; current: Current };   // `Current` is today's View, minus "empty"
```

The reducer keeps its shape — `ask`, `event`, `reset` — but `done` now pushes the finished
turn onto `turns` and clears `current`. `reset` becomes "new conversation" and needs a
visible control plus EN/FR text in `lib/i18n.ts`. The 70 existing tests cover the single-turn
reducer; they will need rewriting, and that is the bulk of the front work.

`lib/api.ts` sends `history` built from `turns` — capped at 4 client-side too, so the
request is not rejected by the server for something the UI could have prevented.

## Plan

| | Task | Depends on |
| :--- | :--- | :--- |
| CONV-01 | Follow-up golden set, 20–30 threads over the existing corpus | — |
| CONV-02 | `Turn` and `history` in `schemas.py`, caps, 422s, unit tests | — |
| CONV-03 | History through `PiiGuard`, server-side, every request | CONV-02 |
| CONV-04 | Retrieval query = previous + current question; measure recall@5 against CONV-01 | CONV-01, CONV-02 |
| CONV-05 | History messages in `block_messages`, token budget, `PROMPT_HASH` | CONV-02 |
| CONV-06 | `cache="off"` when history is present, test | CONV-02 |
| CONV-07 | Front: `turns` list, reducer, new-conversation control, i18n, tests | CONV-02 |
| CONV-08 | `rt-hist-*` attacks in the history, re-run the red-team KPI | CONV-03 |
| CONV-09 | `docs/api_contract.md`, README, `results/EXPERIMENTS.md` | all |

Roughly 2–3 days, with CONV-07 and CONV-01 the largest pieces.

## Done when

- a follow-up that omits its subject retrieves the right sources, with recall@5 for follow-up
  turns reported in `results/EXPERIMENTS.md` for the chosen option and at least one
  alternative;
- a request with no `history` behaves exactly as today, proven by the existing tests passing
  unchanged;
- history over the cap is a 422, not a truncation;
- the red-team KPI still measures 0 leaks with the attacks moved into the history;
- a turn carrying history reports `done.cache == "off"`;
- `docs/api_contract.md` matches the implementation.

## Open decisions

- **C-a. Does a reload keep the thread?** Chosen design says no, matching today. If the jury
  will reload the page mid-demo, the answer changes and C1 has to be revisited — client
  `sessionStorage` is the cheap middle ground and needs no API change.
- **C-b. Does the grounding check stay per-answer?** It only sees the current turn's sources
  (`src/reglens/generation/grounding.py`). A follow-up answer that leans on a fact
  established in an earlier turn can therefore either fail the check or, worse, pass by
  restating something no current source supports. Needs a decision before CONV-05.
- **C-c. Is the LLM rewrite in scope?** Only decidable from CONV-04's measurement. It
  interacts with DOC-04's spend cap, since it doubles LLM calls per question.
- **C-d. Is this in scope at all for the deadline?** Phase 3 has three tasks left (DOC-03,
  DOC-04, DOC-05) and Phase 4 (async ingestion) is six, both **Must**. This is a **Could**
  that costs 2–3 days. It is the more visible feature in a demo; US-08 and US-01 are the
  graded ones.
