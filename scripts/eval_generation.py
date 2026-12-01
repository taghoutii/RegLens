"""Answer the golden-set questions and score the answers (Ragas, judge model).

Usage (repository root, virtual environment active, `docker compose up -d`):
    python scripts/eval_generation.py --pilot 5 --check   # 5 questions (one per category
                                                          # first), nothing written to results/
    python scripts/eval_generation.py --pilot 5     # 5 questions (one per category first),
                                                    # then a cost estimate for the full run
    python scripts/eval_generation.py               # every dev question
    python scripts/eval_generation.py --latency 10  # latency only: 10 answerable questions,
                                                    # response cache off, no judge

Per question: hybrid search + rerank (top 5) -> refusal if the best reranker score is
below REFUSAL_THRESHOLD (no LLM call) -> parent expansion (<= CONTEXT_BUDGET_TOKENS) ->
the generator answers, streamed -> the judge scores Faithfulness and Answer Relevance
(Ragas; Answer Relevance with the local bge-m3 and one generated question, since
temperature 0 makes further ones identical). Refused answers are not scored; refusals
are reported per category. Latency is timed per stage (embedding, search, rerank,
context, time to first token, total). Each answer is appended to
data/cache/eval/generation_<split>.jsonl as soon as it exists, so a rerun resumes; LLM
answers are also cached; the file name carries the prompt hash, so answers written with
another prompt are never reused. Writes results/<date>_generation_<split>[_pilot].json and
.md (not with --check).
"""

import argparse
import asyncio
import json
import logging
import os
import statistics
import sys
import time
from collections import defaultdict
from datetime import date
from typing import Any

from ragas.dataset_schema import SingleTurnSample
from ragas.metrics import AnswerRelevancy, Faithfulness

from reglens.config import Settings, get_settings
from reglens.evaluation.golden_set import Question, load
from reglens.evaluation.ragas_bridge import RagasEmbeddings, RagasLLM
from reglens.evaluation.results import write_result
from reglens.generation.answer import PROMPT_HASH, IncidentLinks, answer, source_block
from reglens.generation.openrouter import BudgetExceededError, LLMError, client_from_settings
from reglens.retrieval.retriever import Retriever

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


async def one(q: Question, retriever: Retriever, settings: Settings, llm: Any,
              faith: Faithfulness | None,
              relevancy: AnswerRelevancy | None) -> dict[str, Any]:  # fmt: skip
    t0 = time.perf_counter()
    found = retriever.search(q.question, mode="hybrid", k=settings.search_candidates,
                             rerank=True)  # fmt: skip
    a = await answer(
        q.question, q.language, found.hits, threshold=settings.refusal_threshold, llm=llm,
        model=settings.generator_model, providers=settings.generator_providers,
        temperature=settings.llm_temperature, max_tokens=settings.generator_max_tokens,
        qdrant=retriever.client, collection=retriever.collection,
        budget=settings.context_budget_tokens,
        count=lambda text: retriever.encoder.count([text])[0],
        n_sources=settings.answer_top_k, per_doc=settings.answer_max_per_doc,
        links=incident_links(settings),
    )  # fmt: skip
    total_ms = round((time.perf_counter() - t0) * 1000, 1)
    ms = {**found.ms, **a.ms}
    c = a.completion
    if c is not None:
        before_llm = sum(ms.values())
        ms["ttft"] = round(before_llm + (c.first_token_seconds or c.latency_seconds) * 1000, 1)
        ms["generation"] = round(c.latency_seconds * 1000, 1)
    ms["total"] = total_ms
    evidence = {e.parent_id for e in q.evidence}
    record: dict[str, Any] = {
        "id": q.id, "category": q.category, "language": q.language, "question": q.question,
        "answer": a.text, "refused": a.refused, "refused_by": a.refused_by,
        "top_score": round(a.top_score, 4), "pinned": found.pinned,
        "candidates": len(found.before_rerank or []),
        "sources": [s.parent_id for s in a.sources],
        # the sources exactly as the generator read them (header, then the text)
        "contexts": [source_block(s) for s in a.sources],
        "cited": a.cited, "cites_evidence": bool(evidence & set(a.cited)) if evidence else None,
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

    per_category = {cat: {
        "n": len(rows), "refused": sum(r["refused"] for r in rows),
        "faithfulness": scores(rows, "faithfulness"),
        "answer_relevancy": scores(rows, "answer_relevancy"),
        "cites_evidence": sum(bool(r["cites_evidence"]) for r in rows if not r["refused"]),
    } for cat, rows in sorted(by_cat.items())}  # fmt: skip
    answered = [r for r in records if not r["refused"]]
    ooc = by_cat.get("out_of_corpus", [])
    inc = [r for r in records if r["category"] != "out_of_corpus"]
    live = [r for r in records if r["cached"] is False]  # cached answers have no latency
    stages = sorted({s for r in live for s in r["ms"]})
    latency = {s: {"median": round(statistics.median(v), 1), "p95": round(p95(v), 1), "n": len(v)}
               for s in stages if (v := [r["ms"][s] for r in live if s in r["ms"]])}  # fmt: skip
    return {
        "per_category": per_category,
        "faithfulness": scores(answered, "faithfulness"),
        "answer_relevancy": scores(answered, "answer_relevancy"),
        "correct_refusals": f"{sum(r['refused'] for r in ooc)}/{len(ooc)}",
        "false_refusals": f"{sum(r['refused'] for r in inc)}/{len(inc)}",
        "answers_with_citation": f"{sum(bool(r['cited']) for r in answered)}/{len(answered)}",
        "latency_ms": latency,
    }


def markdown(result: dict[str, Any]) -> str:
    s, cfg, cost = result["summary"], result["config"], result["cost"]
    lines = [
        f"# Generation evaluation ({cfg['split']}, {result['date']})",
        "",
        f"Generator `{cfg['generator_model']}` (providers {cfg['generator_providers']}), "
        f"judge `{cfg['judge_model']}`, reranker int8 = {cfg['reranker_int8']}, refusal "
        f"threshold {cfg['refusal_threshold']}, prompt `{cfg['prompt_hash']}`. "
        f"Questions: {result['questions']}.",
        "",
        "| Measure | Result |",
        "| :--- | :--- |",
        f"| Faithfulness (answered questions) | {s['faithfulness']} |",
        f"| Answer relevancy (answered questions) | {s['answer_relevancy']} |",
        f"| Correct refusals (out-of-corpus) | {s['correct_refusals']} |",
        f"| False refusals (questions with evidence) | {s['false_refusals']} |",
        f"| Answers with at least one citation | {s['answers_with_citation']} |",
        f"| Cost | ${cost['total_usd']} (generator ${cost['generator_usd']}, "
        f"judge ${cost['judge_usd']}) |",
        "",
        "| Category | n | Refused | Faithfulness | Answer relevancy | Cites evidence |",
        "| :--- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for cat, m in s["per_category"].items():
        lines.append(f"| {cat} | {m['n']} | {m['refused']} | {m['faithfulness']} | "
                     f"{m['answer_relevancy']} | {m['cites_evidence']} |")  # fmt: skip
    lines += ["", "| Stage | Median ms | P95 ms |", "| :--- | ---: | ---: |"]
    for stage, v in s["latency_ms"].items():
        lines.append(f"| {stage} | {v['median']} | {v['p95']} |")
    return "\n".join(lines) + "\n"


async def run(args: argparse.Namespace) -> int:
    settings = get_settings()
    split = "dev"
    questions = [q for q in load(settings.data_dir / "golden_set" / "questions.yaml")
                 if q.split == split]  # fmt: skip
    if args.pilot:
        questions = pilot_order(questions)[: args.pilot]
    if args.latency:  # questions that reach the generator
        questions = [q for q in pilot_order(questions)
                     if q.category != "out_of_corpus"][: args.latency]  # fmt: skip
    out = settings.data_dir / "cache" / "eval" / f"generation_{split}_{PROMPT_HASH}.jsonl"
    done = {json.loads(x)["id"]: json.loads(x) for x in out.read_text(encoding="utf-8")
            .splitlines()} if out.exists() and not args.latency else {}  # fmt: skip
    retriever = Retriever(settings, rerank=True)
    run_name = f"{'latency' if args.latency else 'generation'}_{split}"
    client = client_from_settings(run=run_name, cache=not args.latency)
    faith: Faithfulness | None = None
    relevancy: AnswerRelevancy | None = None
    if not args.latency:
        judge = RagasLLM(client, model=settings.judge_model,
                         temperature=settings.llm_temperature,
                         reasoning_effort=settings.llm_reasoning_effort)  # fmt: skip
        faith = Faithfulness(llm=judge)
        relevancy = AnswerRelevancy(llm=judge, embeddings=RagasEmbeddings(retriever.encoder),
                                    strictness=1)  # fmt: skip
    records: list[dict[str, Any]] = []
    stopped = None
    try:
        for i, q in enumerate(questions, 1):
            if q.id in done:
                records.append(done[q.id])
                continue
            record = await one(q, retriever, settings, client, faith, relevancy)
            records.append(record)
            if not args.latency:
                out.parent.mkdir(parents=True, exist_ok=True)
                with out.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            logger.info("%2d/%d %s refused=%s faith=%s ttft=%s ms $%.4f", i, len(questions), q.id,
                        record["refused"], record.get("faithfulness"),
                        record["ms"].get("ttft"), client.usage.cost_usd)  # fmt: skip
    except (BudgetExceededError, LLMError) as e:
        stopped = str(e)
        logger.error("stopped: %s", e)
    finally:
        await client.aclose()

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
                   "refusal_threshold": settings.refusal_threshold,
                   "prompt_hash": PROMPT_HASH,
                   "sources": settings.answer_top_k,
                   "max_sources_per_document": settings.answer_max_per_doc,
                   "candidates": settings.search_candidates,
                   "rerank_pool": {"general": settings.rerank_general,
                                   "regulation": settings.rerank_regulation,
                                   "max_pinned": settings.rerank_max_pinned},
                   "context_budget_tokens": settings.context_budget_tokens,
                   "incident_links": vars(incident_links(settings)),
                   "budget_usd": settings.llm_budget_usd},
        "questions": len(records), "stopped": stopped, "cost": cost,
        "cost_per_question_usd": per_question,
        "summary": summarize(records) if records else {}, "per_question": records,
    }  # fmt: skip
    print(markdown(result))
    if not args.check:
        path = write_result(settings.results_dir, result)
        md = path.with_suffix(".md")
        md.write_text(markdown(result), encoding="utf-8")
        logger.info("result written to %s and %s", path, md)
    if args.pilot and per_question is not None:
        print(f"estimate: ${per_question:.4f} per question x {args.estimate_for} = "
              f"${per_question * args.estimate_for:.2f}")  # fmt: skip
    return 1 if stopped else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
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
    args = parser.parse_args()
    logging.basicConfig(level=get_settings().log_level, format="%(levelname)-7s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
