"""Correctness of the cached answers: verdicts, key facts, answer correctness, citations.

Usage (repository root, virtual environment active):
    python scripts/eval_correctness.py --only dev-pc-01,dev-log-01,dev-fac-01 --check   # pilot
    python scripts/eval_correctness.py                # every dev question
    python scripts/eval_correctness.py --labels       # the human-label sheet, no judge call
    python scripts/eval_correctness.py --answers results/<date>_generation_dev.json

Reads the answers and the sources the generator read from --answers, by default the
latest results/<date>_generation_<split>.json (pilot files excluded); the generator is never
called. Per answer:
  - verdict accuracy (questions with `expected_verdict`, out-of-corpus questions excluded:
    refusals are measured by the generation run): the judge extracts one label per scope
    (structured output, reason first). A question matches when every scope matches.
  - key-fact accuracy (questions with `key_facts`), in code (reglens/evaluation/correctness.py);
  - answer correctness (questions with `reference_points`: factual and multi-hop, reported
    per category): the judge marks each fixed reference point of
    the golden set covered, contradicted or missing (structured output, reason first; a
    point only partly stated is missing). Score = share of points covered; correct = every
    point covered. Extra content in the answer is not judged here (Faithfulness covers it);
  - citation accuracy, in code: act + article mentions against the cited source headers;
  - source recall, in code: share of the question's evidence parent units among the
    sources the generator received.
Faithfulness and Answer Relevance are copied from the answers file; NaN scores are counted
and reported, not averaged.
Every score is reported per category with its n, plus a macro average (each category
weighted equally). Writes results/<date>_correctness_<split>.json and .md (--split, default
dev; not with --check);
tagged answers (generation_<split>_<tag>, see eval_generation.py --tag) give
results/ablations/<date>_correctness_<split>_<tag>.json only.
"""

import argparse
import asyncio
import csv
import json
import logging
import re
import statistics
import sys
from datetime import date
from pathlib import Path
from typing import Any

from reglens.config import Settings, get_settings
from reglens.corpus.sources import load_corpus
from reglens.evaluation.correctness import (
    CORRECTNESS_PROMPT_HASH,
    FAITHFUL_THRESHOLD,
    VERDICT_PROMPT_HASH,
    check_citations,
    correctness_messages,
    correctness_schema,
    correctness_score,
    facts_found,
    label_family,
    labels_file,
    verdict_messages,
    verdict_schema,
)
from reglens.evaluation.golden_set import Question, load
from reglens.evaluation.results import add_split_argument, latest_result, write_result
from reglens.generation.openrouter import (
    BudgetExceededError,
    LLMError,
    OpenRouterClient,
    client_from_settings,
)
from reglens.text_facts import act_aliases

logger = logging.getLogger("eval_correctness")


def latest_generation(results_dir: Path, split: str) -> Path:
    """The latest full answers file of the main configuration (same-day reruns included;
    pilots and tagged variants are passed with --answers)."""
    path = latest_result(results_dir, f"generation_{split}")
    if path is None:
        raise FileNotFoundError(f"no results/*_generation_{split}.json: run eval_generation.py "
                                "first")  # fmt: skip
    return path


async def judge_json(client: OpenRouterClient, settings: Settings, messages: list[dict[str, str]],
                     schema: dict[str, object], max_tokens: int) -> Any:  # fmt: skip
    """One judge call with structured output; None if the reply is not valid JSON."""
    body = OpenRouterClient.body(
        model=settings.judge_model, messages=messages, temperature=settings.llm_temperature,
        max_tokens=max_tokens, reasoning_effort=settings.llm_reasoning_effort,
        response_format=schema,
    )  # fmt: skip
    completion = await client.chat(body)
    try:
        return json.loads(completion.text)
    except json.JSONDecodeError:
        logger.warning("unreadable judge reply %r", completion.text[:200])
        return None


async def extract_verdict(client: OpenRouterClient, settings: Settings, q: Question,
                          answer: str,
                          scopes: dict[str, list[str]]
                          ) -> tuple[dict[str, str] | None, str | None]:  # fmt: skip
    """(one label per scope, the judge's reason); (None, None) if the reply is unreadable."""
    parsed = await judge_json(client, settings, verdict_messages(q.question, answer, scopes),
                              verdict_schema(scopes), max_tokens=400)  # fmt: skip
    try:
        return {s: str(parsed[s]) for s in scopes}, str(parsed["reason"])
    except (KeyError, TypeError):
        return None, None


async def judge_correctness(client: OpenRouterClient, settings: Settings, q: Question,
                            answer: str) -> dict[str, Any]:  # fmt: skip
    n = len(q.reference_points)
    messages = correctness_messages(q.question, q.reference_points, answer)
    parsed = await judge_json(client, settings, messages, correctness_schema(n), max_tokens=3000)
    points = parsed.get("points", []) if isinstance(parsed, dict) else []
    correct, covered = correctness_score(points, n)
    # each judged point with its text, in reference order
    texts = {i: p for i, p in enumerate(q.reference_points, 1)}
    points = [{"point": texts.get(p.get("number"), "?"), **p}
              for p in sorted(points, key=lambda p: p.get("number", 0))]  # fmt: skip
    return {"correct": correct, "covered_share": covered, "points": points}


async def one(record: dict[str, Any], q: Question, client: OpenRouterClient,
              settings: Settings, aliases: dict[str, str]) -> dict[str, Any]:  # fmt: skip
    answer, refused = record["answer"], record["refused"]
    out: dict[str, Any] = {"id": q.id, "category": q.category, "refused": refused}
    if q.expected_verdict:
        expected = dict(q.expected_verdict)
        scopes = list(expected)
        extracted: dict[str, str] | None
        reason: str | None = None
        if refused:
            extracted = dict.fromkeys(scopes, "REFUSAL")
        elif set(expected.values()) == {"REFUSAL"}:
            extracted = dict.fromkeys(scopes, "ANSWERED")  # should have refused: no call
        else:
            allowed = {s: label_family(label) for s, label in expected.items()}
            extracted, reason = await extract_verdict(client, settings, q, answer, allowed)
        out["verdict"] = {"expected": expected, "extracted": extracted, "reason": reason,
                          "match": extracted == expected}  # fmt: skip
    if q.key_facts:
        found = facts_found(q.key_facts, "" if refused else answer)
        out["key_facts"] = {"facts": q.key_facts, "found": found}
    if q.category == "factual" and not q.reference_points:
        raise ValueError(f"{q.id}: factual question without reference_points")
    if q.reference_points and not refused:  # factual and multi-hop questions
        out["correctness"] = await judge_correctness(client, settings, q, answer)
    if not refused:
        cit = check_citations(answer, record["contexts"], aliases)
        out["citations"] = {"checks": [vars(c) for c in cit.checks],
                            "bare_articles": cit.bare, "quoted": cit.quoted}  # fmt: skip
    evidence = {e.parent_id for e in q.evidence}
    if evidence:  # a refused answer received no source: 0
        received = set(record.get("sources") or [])
        out["source_recall"] = round(len(evidence & received) / len(evidence), 3)
    return out


def mean(values: list[float]) -> float | None:
    return round(statistics.mean(values), 3) if values else None


def summarize(rows: list[dict[str, Any]], generation: list[dict[str, Any]]) -> dict[str, Any]:
    """Per category (with n) and macro average (categories weighted equally)."""
    cats = sorted({r["category"] for r in rows})

    def per_cat(fn: Any) -> dict[str, Any]:
        per = {c: fn([r for r in rows if r["category"] == c]) for c in cats}
        per = {c: v for c, v in per.items() if v["n"]}
        scores = [v["score"] for v in per.values() if v["score"] is not None]
        return {"per_category": per, "macro": mean(scores)}

    def verdicts(rs: list[dict[str, Any]]) -> dict[str, Any]:
        # out-of-corpus questions: refusals, measured by the generation run instead
        vs = [r["verdict"] for r in rs if "verdict" in r and r["category"] != "out_of_corpus"]
        matched = sum(v["match"] for v in vs)
        return {"n": len(vs), "matched": matched, "counts": f"{matched}/{len(vs)}",
                "score": round(matched / len(vs), 3) if vs else None}  # fmt: skip

    def facts(rs: list[dict[str, Any]]) -> dict[str, Any]:
        found = [f for r in rs if "key_facts" in r for f in r["key_facts"]["found"]]
        n_q = sum("key_facts" in r for r in rs)
        return {"n": len(found), "questions": n_q, "found": sum(found),
                "counts": f"{sum(found)}/{len(found)}",
                "score": round(sum(found) / len(found), 3) if found else None}  # fmt: skip

    def correctness(rs: list[dict[str, Any]]) -> dict[str, Any]:
        """Score: share of reference points covered, averaged per question (an unreadable
        reply counts 0). Counts: questions with every point covered (strict correctness)."""
        cs = [r["correctness"] for r in rs if "correctness" in r]
        ok = sum(c["correct"] for c in cs)
        shares = [c["covered_share"] or 0.0 for c in cs]
        return {"n": len(cs), "correct": ok, "counts": f"{ok}/{len(cs)}",
                "score": mean(shares),
                "strict": round(ok / len(cs), 3) if cs else None}  # fmt: skip

    def citations(rs: list[dict[str, Any]]) -> dict[str, Any]:
        cs = [c for r in rs if "citations" in r for c in r["citations"]["checks"]]
        ok = sum(c["status"] == "correct" for c in cs)
        bare = sum(r["citations"]["bare_articles"] for r in rs if "citations" in r)
        quoted = sum(r["citations"]["quoted"] for r in rs if "citations" in r)
        return {"n": len(cs), "correct": ok, "counts": f"{ok}/{len(cs)}",
                "score": round(ok / len(cs), 3) if cs else None,
                "bare_articles_not_checked": bare, "quoted_not_checked": quoted}  # fmt: skip

    def judged(key: str) -> Any:
        """Mean of a Ragas score over the answered questions; NaN scores (unreadable judge
        replies) are counted in `nan`, not averaged."""

        def fn(rs: list[dict[str, Any]]) -> dict[str, Any]:
            ids = {r["id"] for r in rs}
            scored = [g[key] for g in generation if g["id"] in ids and not g["refused"]]
            v = [x for x in scored if x is not None and x == x]
            return {"n": len(v), "nan": len(scored) - len(v), "score": mean(v)}

        return fn

    def source_recall(rs: list[dict[str, Any]]) -> dict[str, Any]:
        v = [r["source_recall"] for r in rs if "source_recall" in r]
        return {"n": len(v), "score": mean(v)}

    wrong = [{"id": r["id"], **c} for r in rows if "citations" in r
             for c in r["citations"]["checks"] if c["status"] != "correct"]  # fmt: skip
    return {
        "verdict_accuracy": per_cat(verdicts),
        "key_fact_accuracy": per_cat(facts),
        "answer_correctness": per_cat(correctness),
        "faithfulness": per_cat(judged("faithfulness")),
        "answer_relevancy": per_cat(judged("answer_relevancy")),
        "citation_accuracy": per_cat(citations),
        "source_recall": per_cat(source_recall),
        "wrong_citations": wrong,
    }


def markdown(result: dict[str, Any]) -> str:
    s = result["summary"]
    cfg = result["config"]
    lines = [f"# Answer correctness (dev, {result['date']})", "",
             f"Answers from `{cfg['answers_file']}`; judge `{cfg['judge_model']}`. "
             "Macro = categories weighted equally.", ""]  # fmt: skip
    for key, title in [("verdict_accuracy", "Verdict accuracy"),
                       ("key_fact_accuracy", "Key-fact accuracy"),
                       ("answer_correctness", "Answer correctness: score = reference points "
                        "covered (mean per question); result = questions with all points "
                        "covered"),
                       ("faithfulness", "Faithfulness"), ("answer_relevancy", "Answer relevancy"),
                       ("citation_accuracy", "Citation accuracy"),
                       ("source_recall", "Source recall (evidence parent units among the "
                        "sources the generator received)")]:  # fmt: skip
        m = s[key]
        lines += [f"## {title} (macro {m['macro']})", "", "| Category | n | Result | Score |",
                  "| :--- | ---: | ---: | ---: |"]  # fmt: skip
        for cat, v in m["per_category"].items():
            shown = str(v.get("counts", "")) or (f"{v['nan']} NaN" if v.get("nan") else "")
            lines.append(f"| {cat} | {v['n']} | {shown} | {v['score']} |")
        lines.append("")
    lines += ["## Wrong citations", "", "| Question | Act | Article | Cited | Status |",
              "| :--- | :--- | ---: | :--- | :--- |"]  # fmt: skip
    for w in s["wrong_citations"]:
        lines.append(f"| {w['id']} | {w['act']} | {w['article']} | {', '.join(w['cited'])} | "
                     f"{w['status']} |")  # fmt: skip
    return "\n".join(lines) + "\n"


def write_labels(path: Path, records: list[dict[str, Any]], questions: dict[str, Question]) -> int:
    """The sheet to label by hand: no judge score in it."""
    rows = [r for r in records if not r["refused"]]
    with path.open("w", encoding="utf-8-sig", newline="") as fh:  # BOM: Excel reads UTF-8
        w = csv.writer(fh, delimiter=";")
        w.writerow(["id", "category", "language", "question", "sources", "answer",
                    "reference_answer", "verdict_scopes",
                    "faithful", "correct", "verdict"])  # fmt: skip
        for r in rows:
            q = questions[r["id"]]
            scopes = "; ".join(q.expected_verdict) if q.expected_verdict else ""
            w.writerow([r["id"], r["category"], r["language"], r["question"],
                        "\n\n".join(r["contexts"]), r["answer"], q.reference_answer, scopes,
                        "", "", ""])  # fmt: skip
    return len(rows)


async def run(args: argparse.Namespace) -> int:
    settings = get_settings()
    answers_file = (
        Path(args.answers) if args.answers else latest_generation(settings.results_dir, args.split)
    )
    generation = json.loads(answers_file.read_text(encoding="utf-8"))["per_question"]
    # a tagged variant of the answers (generation_dev_<tag>, maybe with a same-day _<n>)
    # gives its tag to the result file; a same-day rerun (_<n>) or a pilot is no variant
    match = re.search(rf"_generation_{args.split}_([A-Za-z]\w*?)(?:_\d+)?$", answers_file.stem)
    variant = f"_{match.group(1)}" if match and match.group(1) != "pilot" else ""
    missing = [g["id"] for g in generation if not g["refused"] and "contexts" not in g]
    if missing:
        raise SystemExit(f"{answers_file.name}: no source blocks for {missing}; "
                         "re-run eval_generation.py")  # fmt: skip
    questions = {q.id: q for q in load(settings.data_dir / "golden_set" / "questions.yaml")}
    if args.labels:
        path = settings.data_dir / "golden_set" / labels_file(args.split)
        n = write_labels(path, generation, questions)
        logger.info("%d answered questions written to %s", n, path)
        return 0
    records = [g for g in generation if not args.only or g["id"] in args.only.split(",")]
    aliases = act_aliases(load_corpus(settings.data_dir / "sources.yaml"))
    client = client_from_settings(run=f"correctness_{args.split}")
    rows: list[dict[str, Any]] = []
    stopped = None
    try:
        for i, record in enumerate(records, 1):
            row = await one(record, questions[record["id"]], client, settings, aliases)
            rows.append(row)
            logger.info("%2d/%d %s verdict=%s facts=%s correct=%s $%.4f", i, len(records),
                        row["id"], row.get("verdict", {}).get("match"),
                        row.get("key_facts", {}).get("found"),
                        row.get("correctness", {}).get("correct"),
                        client.usage.cost_usd)  # fmt: skip
    except (BudgetExceededError, LLMError) as e:
        stopped = str(e)
        logger.error("stopped: %s", e)
    finally:
        await client.aclose()
    cost = {"total_usd": round(client.usage.cost_usd, 5), "calls": client.usage.calls,
            "cached_calls": client.usage.cached}  # fmt: skip
    result = {
        "date": date.today().isoformat(),
        "name": f"correctness_{args.split}" + variant + ("_pilot" if args.only else ""),
        "config": {"answers_file": answers_file.name, "judge_model": settings.judge_model,
                   "temperature": settings.llm_temperature,
                   "reasoning_effort": settings.llm_reasoning_effort,
                   "faithful_threshold": FAITHFUL_THRESHOLD,
                   "verdict_prompt_hash": VERDICT_PROMPT_HASH,
                   "correctness_prompt_hash": CORRECTNESS_PROMPT_HASH,
                   "budget_usd": settings.llm_budget_usd},
        "questions": len(rows), "stopped": stopped, "cost": cost,
        "cost_per_question_usd": round(cost["total_usd"] / len(rows), 5) if rows else None,
        "summary": summarize(rows, generation), "per_question": rows,
    }  # fmt: skip
    print(markdown(result))
    print(f"cost ${cost['total_usd']} ({cost['calls']} calls, {cost['cached_calls']} cached)")
    if not args.check and variant:  # a tagged variant: JSON only, in results/ablations/
        logger.info("result written to %s", write_result(settings.ablations_dir, result))
    elif not args.check:
        path = write_result(settings.results_dir, result)
        path.with_suffix(".md").write_text(markdown(result), encoding="utf-8")
        logger.info("result written to %s", path)
    return 1 if stopped else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    add_split_argument(parser)
    parser.add_argument("--only", help="comma-separated question ids (pilot)")
    parser.add_argument("--answers", help="answers file (default: the latest full "
                        "results/<date>_generation_<split>.json)")  # fmt: skip
    parser.add_argument("--check", action="store_true", help="print only; write nothing")
    parser.add_argument("--labels", action="store_true",
                        help="write data/golden_set/human_labels_<split>.csv "
                             "(no judge call)")  # fmt: skip
    args = parser.parse_args()
    logging.basicConfig(level=get_settings().log_level, format="%(levelname)-7s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
