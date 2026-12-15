"""Answer the golden-set questions and score the answers (Ragas, judge model).

Usage (repository root, virtual environment active, `docker compose up -d`):
    python scripts/eval_generation.py --pilot 5 --check   # 5 questions (one per category
                                                          # first), nothing written to results/
    python scripts/eval_generation.py --pilot 5     # 5 questions (one per category first),
                                                    # then a cost estimate for the full run
    python scripts/eval_generation.py               # every dev question
    python scripts/eval_generation.py --latency 10  # latency only: 10 answerable questions,
                                                    # response cache off, no judge
    python scripts/eval_generation.py --verify results/<date>_generation_dev.json
                                                    # no LLM call: does this answers file
                                                    # match the current pipeline?
    python scripts/eval_generation.py --tag packing  # a pipeline variant under test: writes
                                    # results/ablations/<date>_generation_dev_packing.json
    python scripts/eval_generation.py --upload-dataset   # the split's golden questions as the
                                                         # Langfuse dataset reglens-<split>
    python scripts/eval_generation.py --langfuse --check # replay the stored answers (response
                                    # cache only, no paid call) as a Langfuse experiment run

Per question: hybrid search, 20 candidates reranked -> 5 sources, parent expansion (<=
CONTEXT_BUDGET_TOKENS) -> the generator answers or refuses (the refusal sentence alone),
streamed -> the judge scores Faithfulness
and Answer Relevance (Ragas; Answer Relevance with the local bge-m3 and one generated
question, since temperature 0 makes further ones identical). Refused answers are not
scored; refusals are reported per category; NaN scores are counted, not averaged. Latency
is timed per stage (embedding, search, rerank, context, time to first token, total).
Each answer is appended to data/cache/eval/generation_<split>.jsonl with the hash of its
generator request (prompt, source blocks, model settings); a rerun reuses a stored answer
only when the rebuilt request has the same hash, so any change to retrieval, sources or
prompt produces a new answer. LLM responses are also cached by request. Writes
results/<date>_generation_<split>[_pilot].json (not with --check or --verify; the summary
is printed);
with --tag, results/ablations/<date>_generation_<split>_<tag>.json only.
Tracing (reglens/observability/tracing.py) is on only with --langfuse (and for
--upload-dataset), so evaluation runs leave no trace: one trace per question (retrieval,
source choice, generator call, grounding check), scored with refused_by and grounded.
With --langfuse, every answer must be the stored one, replayed from the response cache
(a missing one stops the run before any call), and each trace is linked to its item of the
dataset reglens-<split> as one experiment run, with Faithfulness and Answer Relevance as
scores.
"""

import argparse
import asyncio
import functools
import json
import logging
import os
import statistics
import sys
import time
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

from ragas.dataset_schema import SingleTurnSample
from ragas.metrics import AnswerRelevancy, Faithfulness

from reglens.config import Settings, get_settings
from reglens.corpus.sources import load_corpus
from reglens.evaluation.golden_set import Question, load
from reglens.evaluation.ragas_bridge import RagasEmbeddings, RagasLLM
from reglens.evaluation.results import add_split_argument, write_result
from reglens.generation.answer import (
    PROMPT_HASH,
    IncidentLinks,
    citation_acts,
    complete,
    generator_body,
    prepare,
    source_block,
    trace_scores,
)
from reglens.generation.openrouter import (
    BudgetExceededError,
    LLMError,
    OpenRouterClient,
    client_from_settings,
)
from reglens.observability import tracing
from reglens.retrieval.retriever import Retriever
from reglens.text_facts import act_aliases

logger = logging.getLogger("eval_generation")
CATEGORY_ORDER = ["factual", "policy_compliance", "logs", "register", "out_of_corpus",
                  "multi_hop"]  # fmt: skip


def pilot_order(questions: list[Question]) -> list[Question]:
    """Round robin over the categories, so a small pilot covers all of them."""
    by_cat: dict[str, list[Question]] = defaultdict(list)
    for q in questions:
        by_cat[q.category].append(q)
    order: list[Question] = []
    while any(by_cat.values()):
        for cat in CATEGORY_ORDER:
            if by_cat.get(cat):
                order.append(by_cat[cat].pop(0))
    return order


def p95(values: list[float]) -> float:
    return statistics.quantiles(values, n=20, method="inclusive")[-1] if len(values) > 1 \
        else values[0]  # fmt: skip


def incident_links(settings: Settings) -> IncidentLinks:
    s = settings
    return IncidentLinks(s.incident_rule_major, s.incident_rule_non_major,
                         s.incident_policy_topic, s.incident_policy_section)  # fmt: skip


@functools.cache
def follow_acts(sources_file: Path) -> dict[str, str]:
    """Reference key -> doc_id, for citation following (read once)."""
    return citation_acts(load_corpus(sources_file))


@functools.cache
def guard_aliases(sources_file: Path) -> dict[str, str]:
    """Act name -> doc_id, for the grounding check (read once)."""
    return act_aliases(load_corpus(sources_file))


def prepare_question(q: Question, retriever: Retriever, settings: Settings) -> tuple[Any, Any]:
    """(search result, prepared answer): everything before the LLM call."""
    found = retriever.search(q.question, mode="hybrid", k=settings.search_candidates,
                             rerank=True)  # fmt: skip
    acts = follow_acts(settings.sources_file) if settings.follow_citations else None
    prepared = prepare(
        q.question, q.language, found.hits,
        model=settings.generator_model, providers=settings.generator_providers,
        temperature=settings.llm_temperature, max_tokens=settings.generator_max_tokens,
        qdrant=retriever.client, collection=retriever.collection,
        budget=settings.context_budget_tokens,
        count=lambda text: retriever.encoder.count([text])[0],
        n_sources=settings.answer_top_k, per_doc=settings.answer_max_per_doc,
        links=incident_links(settings), acts=acts, vector=found.vector,
    )  # fmt: skip
    return found, prepared


async def one(q: Question, retriever: Retriever, settings: Settings, llm: Any,
              faith: Faithfulness | None, relevancy: AnswerRelevancy | None,
              previous: dict[str, Any] | None = None, *, run_name: str = "",
              replay: bool = False) -> dict[str, Any]:  # fmt: skip
    """One question, in one trace when tracing is on. `previous`: its record from the
    resume file, reused only when the generator request (prompt, sources, settings) is
    identical and the record went through the grounding check. With `replay`, the stored
    answer is required and regenerated through `llm` (a cache-only client), so the trace
    holds the generator call and the grounding check; the stored record is returned."""
    metadata = {"question_id": q.id, "split": q.split, "run": run_name,
                "prompt_hash": PROMPT_HASH}  # fmt: skip
    with tracing.trace("question", metadata=metadata, input=q.question) as root:
        record = await _one(q, retriever, settings, llm, faith, relevancy, previous, replay)
        root.update(output=record["answer"])
        for name, value in ragas_scores(record):
            tracing.score_trace(name, value)
        return record


def ragas_scores(record: dict[str, Any]) -> list[tuple[str, float]]:
    """Faithfulness and Answer Relevance as trace scores, named as in the reported results.
    An answered out-of-corpus question (a refusal failure) gets them with the suffix
    _out_of_corpus, so the averages in Langfuse cover the same answers as the reported
    ones: answered questions with evidence."""
    suffix = "_out_of_corpus" if record.get("category") == "out_of_corpus" else ""
    return [(k + suffix, float(record[k])) for k in ("faithfulness", "answer_relevancy")
            if record.get(k) is not None and record[k] == record[k]]  # fmt: skip


async def _one(q: Question, retriever: Retriever, settings: Settings, llm: Any,
               faith: Faithfulness | None, relevancy: AnswerRelevancy | None,
               previous: dict[str, Any] | None, replay: bool) -> dict[str, Any]:  # fmt: skip
    t0 = time.perf_counter()
    found, prepared = prepare_question(q, retriever, settings)
    key = OpenRouterClient.request_key(prepared.body)
    reusable = previous is not None and previous.get("request_key") == key \
        and "ungrounded" in previous  # fmt: skip
    if replay:
        if not reusable or previous is None:
            raise LLMError(f"{q.id}: no stored answer for this request (replay only)")
        a = await complete(prepared, llm, guard_aliases(settings.sources_file))
        if a.text != previous["answer"] or a.refused_by != previous.get("refused_by"):
            raise LLMError(f"{q.id}: the replayed answer differs from the stored one")
        return {**previous, "cached": True, "reused": True}
    if reusable and previous is not None:
        refused_by = previous.get("refused_by")
        trace_scores(refused_by, grounded=None if refused_by == "model" else refused_by is None)
        return {**previous, "cached": True, "reused": True}  # no call: not a latency sample
    a = await complete(prepared, llm, guard_aliases(settings.sources_file))
    total_ms = round((time.perf_counter() - t0) * 1000, 1)
    ms = {**found.ms, **a.ms}
    c = a.completion
    if c is not None:
        before_llm = sum(ms.values())
        ms["ttft"] = round(before_llm + (c.first_token_seconds or c.latency_seconds) * 1000, 1)
        ms["generation"] = round(c.latency_seconds * 1000, 1)
    ms["total"] = total_ms
    record: dict[str, Any] = {
        "id": q.id, "category": q.category, "language": q.language, "question": q.question,
        "answer": a.text, "refused": a.refused, "refused_by": a.refused_by,
        # grounding check: the ungrounded items, and the generator's own text when replaced
        "ungrounded": a.ungrounded,
        "generated": c.text if c is not None and a.refused_by == "guard" else None,
        "pinned": found.pinned,
        "candidates": len(found.before_rerank or []),
        "sources": [s.parent_id for s in a.sources],
        # the sources exactly as the generator read them (header, then the text)
        "contexts": [source_block(s) for s in a.sources],
        "request_key": key,  # hash of the generator request
        "cited": a.cited,
        "ms": ms, "cached": c.cached if c else None,
        "generator": {"model": c.model, "provider": c.provider, "cost_usd": c.cost_usd,
                      "input_tokens": c.input_tokens, "output_tokens": c.output_tokens}
        if c else None,
    }  # fmt: skip
    if not a.refused and faith is not None and relevancy is not None:
        # The judge reads the sources exactly as the generator did.
        sample = SingleTurnSample(user_input=q.question, response=a.text,
                                  retrieved_contexts=record["contexts"])  # fmt: skip
        record["faithfulness"] = await faith.single_turn_ascore(sample)
        record["answer_relevancy"] = await relevancy.single_turn_ascore(sample)
    return record


def summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
    by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in records:
        by_cat[r["category"]].append(r)

    def scores(rows: list[dict[str, Any]], key: str) -> float | None:
        vals = [r[key] for r in rows if r.get(key) is not None and r[key] == r[key]]  # not NaN
        return round(statistics.mean(vals), 3) if vals else None

    def nan(rows: list[dict[str, Any]], key: str) -> int:
        """Answered questions without a usable score (NaN or missing): counted, not averaged."""
        usable = [r for r in rows if r.get(key) is not None and r[key] == r[key]]
        return sum(not r["refused"] for r in rows) - sum(not r["refused"] for r in usable)

    per_category = {cat: {
        "n": len(rows), "refused": sum(r["refused"] for r in rows),
        "faithfulness": scores(rows, "faithfulness"),
        "answer_relevancy": scores(rows, "answer_relevancy"),
        "faithfulness_nan": nan(rows, "faithfulness"),
        "answer_relevancy_nan": nan(rows, "answer_relevancy"),
    } for cat, rows in sorted(by_cat.items())}  # fmt: skip
    ooc = by_cat.get("out_of_corpus", [])
    inc = [r for r in records if r["category"] != "out_of_corpus"]
    # Overall Faithfulness and Answer Relevance: answered questions with evidence only (the
    # scope of the reported results). An answered out-of-corpus question is a refusal
    # failure, counted under correct_refusals and listed apart.
    answered = [r for r in inc if not r["refused"]]
    live = [r for r in records if r["cached"] is False]  # cached answers have no latency
    stages = sorted({s for r in live for s in r["ms"]})
    latency = {s: {"median": round(statistics.median(v), 1), "p95": round(p95(v), 1), "n": len(v)}
               for s in stages if (v := [r["ms"][s] for r in live if s in r["ms"]])}  # fmt: skip
    return {
        "per_category": per_category,
        "faithfulness": scores(answered, "faithfulness"),
        "answer_relevancy": scores(answered, "answer_relevancy"),
        "faithfulness_nan": nan(answered, "faithfulness"),
        "answer_relevancy_nan": nan(answered, "answer_relevancy"),
        "answered_with_evidence": len(answered),
        "out_of_corpus_answered": [r["id"] for r in ooc if not r["refused"]],
        "correct_refusals": f"{sum(r['refused'] for r in ooc)}/{len(ooc)}",
        "false_refusals": f"{sum(r['refused'] for r in inc)}/{len(inc)}",
        # who refused: the generator ("model") or the grounding check ("guard")
        "correct_refusals_by": {
            by: sum(r.get("refused_by") == by for r in ooc) for by in ("model", "guard")
        },
        "false_refusals_by": {
            by: sum(r.get("refused_by") == by for r in inc) for by in ("model", "guard")
        },  # fmt: skip
        "latency_ms": latency,
    }


def markdown(result: dict[str, Any]) -> str:
    s, cfg, cost = result["summary"], result["config"], result["cost"]
    lines = [
        f"# Generation evaluation ({cfg['split']}, {result['date']})",
        "",
        f"Generator `{cfg['generator_model']}` (providers {cfg['generator_providers']}), "
        f"judge `{cfg['judge_model']}`, reranker int8 = {cfg['reranker_int8']}, "
        f"prompt `{cfg['prompt_hash']}`. "
        f"Questions: {result['questions']}.",
        "",
        "| Measure | Result |",
        "| :--- | :--- |",
        f"| Faithfulness ({s['answered_with_evidence']} answered questions with evidence) | "
        f"{s['faithfulness']} ({s['faithfulness_nan']} NaN, not averaged) |",
        f"| Answer relevancy ({s['answered_with_evidence']} answered questions with evidence) | "
        f"{s['answer_relevancy']} ({s['answer_relevancy_nan']} NaN, not averaged) |",
        f"| Correct refusals (out-of-corpus) | {s['correct_refusals']} "
        f"(model {s['correct_refusals_by']['model']}, guard {s['correct_refusals_by']['guard']}; "
        f"answered: {', '.join(s['out_of_corpus_answered']) or 'none'}) |",
        f"| False refusals (questions with evidence) | {s['false_refusals']} "
        f"(model {s['false_refusals_by']['model']}, guard {s['false_refusals_by']['guard']}) |",
        f"| Cost | ${cost['total_usd']} (generator ${cost['generator_usd']}, "
        f"judge ${cost['judge_usd']}) |",
        "",
        "| Category | n | Refused | Faithfulness | Answer relevancy |",
        "| :--- | ---: | ---: | ---: | ---: |",
    ]
    for cat, m in s["per_category"].items():
        lines.append(f"| {cat} | {m['n']} | {m['refused']} | {m['faithfulness']} | "
                     f"{m['answer_relevancy']} |")  # fmt: skip
    lines += ["", "| Stage | Median ms | P95 ms |", "| :--- | ---: | ---: |"]
    for stage, v in s["latency_ms"].items():
        lines.append(f"| {stage} | {v['median']} | {v['p95']} |")
    return "\n".join(lines) + "\n"


def dataset_name(split: str) -> str:
    return f"reglens-{split}"


def upload_dataset(questions: list[Question], split: str) -> int:
    """The split's golden questions as the Langfuse dataset reglens-<split>; an item's id
    is the question id, so a new upload updates the items in place."""
    lf, name = tracing.client(), dataset_name(split)
    try:
        lf.create_dataset(name=name, description=f"RegLens golden set, {split} split",
                          metadata={"split": split})  # fmt: skip
    except Exception as e:  # already there: its items are updated below
        logger.info("dataset %s not created (%s)", name, type(e).__name__)
    for q in questions:
        lf.create_dataset_item(
            dataset_name=name, id=q.id,
            input={"question": q.question, "language": q.language},
            expected_output={"reference_answer": q.reference_answer,
                             "expected_verdict": q.expected_verdict},
            metadata={"category": q.category, "split": split,
                      "evidence": [e.parent_id for e in q.evidence]},
        )  # fmt: skip
    tracing.flush()
    print(f"{len(questions)} questions uploaded to the Langfuse dataset {name}")
    return 0


def linked_run(questions: list[Question], split: str, run_name: str,
               answer: Any) -> list[dict[str, Any]]:  # fmt: skip
    """Run `answer(q)` for every question as one Langfuse experiment on the dataset
    reglens-<split> (one linked trace per item, sequential; the scores are set by `one`
    on each trace, so no evaluator observation is added). Returns the records of the
    questions that succeeded, in order."""
    lf = tracing.client()
    items = {item.id: item for item in lf.get_dataset(dataset_name(split)).items}
    missing = [q.id for q in questions if q.id not in items]
    if missing:
        raise ValueError(f"not in the dataset {dataset_name(split)}: {missing} "
                         "(run --upload-dataset first)")  # fmt: skip
    by_id = {q.id: q for q in questions}

    async def task(*, item: Any, **_: Any) -> dict[str, Any]:
        result: dict[str, Any] = await answer(by_id[item.id])
        return result

    result = lf.run_experiment(
        name=dataset_name(split), run_name=f"{run_name} {date.today().isoformat()} {PROMPT_HASH}",
        data=[items[q.id] for q in questions], task=task,
        max_concurrency=1, metadata={"prompt_hash": PROMPT_HASH, "split": split},
    )  # fmt: skip
    done = {r.output["id"]: r.output for r in result.item_results if isinstance(r.output, dict)}
    return [done[q.id] for q in questions if q.id in done]


async def run(args: argparse.Namespace) -> int:
    settings = get_settings()
    split = args.split
    variant = f"_{args.tag}" if args.tag else ""  # suffix of the result and resume files
    questions = [q for q in load(settings.data_dir / "golden_set" / "questions.yaml")
                 if q.split == split]  # fmt: skip
    if args.pilot:
        questions = pilot_order(questions)[: args.pilot]
    if args.latency:  # questions that reach the generator
        questions = [q for q in pilot_order(questions)
                     if q.category != "out_of_corpus"][: args.latency]  # fmt: skip
    if not questions:  # nothing to evaluate: stop before loading any model or calling an LLM
        logger.error("no %s questions in the golden set", split)
        return 1
    # Only a replay is traced (and the dataset upload needs the client): a run, a latency
    # sample or a check leaves no trace.
    traced = bool(args.langfuse or args.upload_dataset) and tracing.init(settings)
    if (args.langfuse or args.upload_dataset) and not traced:
        logger.error("--langfuse and --upload-dataset need LANGFUSE_PUBLIC_KEY and "
                     "LANGFUSE_SECRET_KEY")  # fmt: skip
        return 1
    if args.upload_dataset:
        return upload_dataset(questions, split)
    started = time.perf_counter()
    retriever = Retriever(settings, rerank=True)
    if args.verify:
        return verify(Path(args.verify), questions, retriever, settings)
    # Resume file: one record per question; a record is reused only when its generator
    # request (prompt, source blocks, model settings) is identical to the one rebuilt now.
    # A variant has its own resume file, read after the main one: its new answers never
    # replace the main ones, and unchanged requests still reuse the main answers.
    main_out = settings.data_dir / "cache" / "eval" / f"generation_{split}.jsonl"
    out = main_out.with_name(f"generation_{split}{variant}.jsonl")
    done: dict[str, Any] = {}
    for f in dict.fromkeys([main_out, out]):
        if f.exists() and not args.latency:
            done |= {json.loads(x)["id"]: json.loads(x)
                     for x in f.read_text(encoding="utf-8").splitlines()}  # fmt: skip
    run_name = f"{'latency' if args.latency else 'generation'}_{split}{variant}"
    # --langfuse replays stored answers: the client answers from the response cache only.
    client = client_from_settings(run=run_name, cache=not args.latency,
                                  cache_only=args.langfuse)  # fmt: skip
    faith: Faithfulness | None = None
    relevancy: AnswerRelevancy | None = None
    if not args.latency and not args.langfuse:  # a replay reuses the stored scores
        judge = RagasLLM(client, model=settings.judge_model,
                         temperature=settings.llm_temperature,
                         reasoning_effort=settings.llm_reasoning_effort)  # fmt: skip
        faith = Faithfulness(llm=judge)
        relevancy = AnswerRelevancy(llm=judge, embeddings=RagasEmbeddings(retriever.encoder),
                                    strictness=1)  # fmt: skip
    records: list[dict[str, Any]] = []
    stopped = None
    loop_start = time.perf_counter()
    try:
        if args.langfuse:
            # In a worker thread (asyncio.to_thread copies the context), so the experiment
            # runs without a running event loop and its item roots get the trace name.
            try:
                meta = {"split": split, "run": run_name, "prompt_hash": PROMPT_HASH}
                with tracing.attributes("question", metadata=meta):
                    records = await asyncio.to_thread(
                        linked_run, questions, split, run_name,
                        lambda q: one(q, retriever, settings, client, None, None,
                                      done.get(q.id), run_name=run_name, replay=True),
                    )  # fmt: skip
            except Exception as e:  # a Langfuse error stops the replay, never an answer
                raise ValueError(f"Langfuse run failed: {type(e).__name__}: {e}") from e
            if len(records) < len(questions):  # an item failed (logged by Langfuse)
                stopped = f"{len(questions) - len(records)} questions not replayed"
        for i, q in enumerate([] if args.langfuse else questions, 1):
            previous = done.get(q.id)
            record = await one(q, retriever, settings, client, faith, relevancy, previous,
                               run_name=run_name)  # fmt: skip
            records.append(record)
            if not args.latency and not record.get("reused"):
                out.parent.mkdir(parents=True, exist_ok=True)
                with out.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            logger.info("%2d/%d %s refused=%s faith=%s ttft=%s ms $%.4f", i, len(questions), q.id,
                        record["refused"], record.get("faithfulness"),
                        record["ms"].get("ttft"), client.usage.cost_usd)  # fmt: skip
    except (BudgetExceededError, LLMError, ValueError) as e:
        stopped = str(e)
        logger.error("stopped: %s", e)
    finally:
        await client.aclose()
        tracing.flush()
    if traced:
        loop_seconds = time.perf_counter() - loop_start
        print(f"tracing: {tracing.overhead_seconds():.2f} s in tracing calls (flush included) "
              f"of {loop_seconds:.1f} s for {len(records)} questions; "
              f"{time.perf_counter() - started:.1f} s with model loading")  # fmt: skip

    generator_cost = sum((r["generator"] or {}).get("cost_usd", 0.0) for r in records
                         if r["cached"] is False)  # fmt: skip
    cost = {"total_usd": round(client.usage.cost_usd, 5),
            "generator_usd": round(generator_cost, 5),
            "judge_usd": round(client.usage.cost_usd - generator_cost, 5),
            "calls": client.usage.calls, "cached_calls": client.usage.cached}  # fmt: skip
    new = [r for r in records if r["cached"] is not True]
    per_question = round(cost["total_usd"] / len(new), 5) if new else None
    result = {
        "date": date.today().isoformat(),
        "name": run_name + ("_pilot" if args.pilot else ""),
        "config": {"split": split, "generator_model": settings.generator_model,
                   "generator_providers": settings.generator_providers,
                   "judge_model": settings.judge_model, "temperature": settings.llm_temperature,
                   "reasoning_effort": settings.llm_reasoning_effort,
                   "embedding_model": settings.embedding_model,
                   "reranker_model": settings.reranker_model,
                   "reranker_int8": settings.reranker_int8,
                   "torch_threads": settings.torch_threads,
                   "logical_cpus": os.cpu_count(),
                   "response_cache": not args.latency,
                   "prompt_hash": PROMPT_HASH,
                   "sources": settings.answer_top_k,
                   "max_sources_per_document": settings.answer_max_per_doc,
                   "candidates": settings.search_candidates,
                   "rerank_pool": {"general": settings.rerank_general,
                                   "regulation": settings.rerank_regulation,
                                   "max_pinned": settings.rerank_max_pinned},
                   "context_budget_tokens": settings.context_budget_tokens,
                   "incident_links": vars(incident_links(settings)),
                   "follow_citations": settings.follow_citations,
                   "budget_usd": settings.llm_budget_usd},
        "questions": len(records), "stopped": stopped, "cost": cost,
        "cost_per_question_usd": per_question,
        "summary": summarize(records) if records else {}, "per_question": records,
    }  # fmt: skip
    print(markdown(result))
    if not args.check and args.tag:  # a variant: JSON only, in results/ablations/
        logger.info("result written to %s", write_result(settings.ablations_dir, result))
    elif not args.check:
        logger.info("result written to %s", write_result(settings.results_dir, result))
    if args.pilot and per_question is not None:
        print(f"estimate: ${per_question:.4f} per question x {args.estimate_for} = "
              f"${per_question * args.estimate_for:.2f}")  # fmt: skip
    return 1 if stopped else 0


def verify(answers_file: Path, questions: list[Question], retriever: Retriever,
           settings: Settings) -> int:  # fmt: skip
    """Rebuild every question's generator request with the current pipeline (no LLM call)
    and compare it with the request behind the stored answer (its question and source
    blocks). Prints the differences; 0 = the answers file matches the pipeline."""
    stored = {r["id"]: r for r in json.loads(answers_file.read_text(encoding="utf-8"))
              ["per_question"]}  # fmt: skip
    differences = []
    for q in questions:
        r = stored.get(q.id)
        _, prepared = prepare_question(q, retriever, settings)
        if r is None:
            differences.append(f"{q.id}: not in {answers_file.name}")
        elif r.get("request_key") is None:  # an answer refused before any LLM call
            differences.append(f"{q.id}: no generator request in {answers_file.name}")
        else:
            old = generator_body(q.question, q.language, r["contexts"],
                                 model=settings.generator_model,
                                 providers=settings.generator_providers,
                                 temperature=settings.llm_temperature,
                                 max_tokens=settings.generator_max_tokens)  # fmt: skip
            if OpenRouterClient.request_key(old) != OpenRouterClient.request_key(prepared.body):
                new_parents = [s.parent_id for s in prepared.sources]
                differences.append(f"{q.id}: request differs (sources {r['sources']} -> "
                                   f"{new_parents})")  # fmt: skip
        logger.info("%s checked", q.id)
    print(f"{len(questions)} questions checked against {answers_file.name}: "
          f"{len(differences)} differences")  # fmt: skip
    for d in differences:
        print("  " + d)
    return 1 if differences else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    add_split_argument(parser)
    parser.add_argument("--pilot", type=int, metavar="N", help="pilot on N questions")
    parser.add_argument("--estimate-for", type=int, default=32)
    parser.add_argument(
        "--check",
        action="store_true",
        help="print only; write nothing to results/ (the call log remains)",
    )
    parser.add_argument(
        "--latency",
        type=int,
        metavar="N",
        help="latency run: N answerable questions, response cache off, no judge",
    )
    parser.add_argument(
        "--verify",
        metavar="ANSWERS_JSON",
        help="no LLM call: check that this answers file matches the current pipeline",
    )
    parser.add_argument(
        "--langfuse",
        action="store_true",
        help="replay the stored answers (response cache only) as a Langfuse experiment run "
        "on the dataset reglens-<split>, with Faithfulness and Answer Relevance as scores",
    )
    parser.add_argument(
        "--upload-dataset",
        action="store_true",
        help="upload the split's golden questions as the Langfuse dataset reglens-<split>",
    )
    parser.add_argument(
        "--tag",
        help="a variant of the pipeline under test: writes generation_dev_<TAG> result (in "
        "results/ablations/, JSON only) and resume files, so the main ones are kept",
    )
    args = parser.parse_args()
    if args.tag and not args.tag.isidentifier():
        parser.error(f"--tag must be letters, digits or underscores: {args.tag}")
    logging.basicConfig(level=get_settings().log_level, format="%(levelname)-7s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
