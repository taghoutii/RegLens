"""Agreement between the judge and the labels in data/golden_set/human_labels_<split>.csv.

Usage (repository root, virtual environment active):
    python scripts/eval_agreement.py

Reads the labels (columns faithful, correct, verdict), the latest
results/<date>_generation_<split>.json (Faithfulness) and results/<date>_correctness_<split>.json
(answer correctness, verdicts). Three comparisons, each with raw agreement and Cohen's
kappa:
  - faithful: the label against Faithfulness >= FAITHFUL_THRESHOLD (0.8, fixed in
    reglens/evaluation/correctness.py before any label existed), on every answered question;
  - correct: the label against the judge's answer correctness (every reference point
    covered, none contradicted), on every question with reference points (factual and
    multi-hop) that has a label;
  - verdict: the label against the judge's extracted verdict, one item per scope.
Every disagreement is listed with the answer and the judge's reason. For Faithfulness the
reasons are the statements Ragas judged unsupported, recovered by scoring those answers
again through the response cache (no new call when the cache holds them).
Writes results/<date>_agreement_<split>.json and .md (--split, default dev).
"""

import argparse
import asyncio
import csv
import json
import logging
import sys
from datetime import date
from pathlib import Path
from typing import Any

from langchain_core.outputs import LLMResult
from langchain_core.prompt_values import PromptValue
from ragas.dataset_schema import SingleTurnSample
from ragas.metrics import Faithfulness

from reglens.config import get_settings
from reglens.evaluation.correctness import (
    FAITHFUL_THRESHOLD,
    agreement,
    labels_file,
    parse_human_verdict,
)
from reglens.evaluation.ragas_bridge import RagasLLM
from reglens.evaluation.results import add_split_argument, latest_result, write_result
from reglens.generation.openrouter import client_from_settings

logger = logging.getLogger("eval_agreement")


class RecordingLLM(RagasLLM):
    """The judge, keeping every reply (to read the reasons behind a Ragas score)."""

    replies: list[str]

    async def agenerate_text(self, prompt: PromptValue, n: int = 1,
                             temperature: float | None = None, stop: list[str] | None = None,
                             callbacks: Any = None) -> LLMResult:  # fmt: skip
        result = await super().agenerate_text(prompt, n, temperature, stop, callbacks)
        self.replies.append(result.generations[0][0].text)
        return result


def unsupported_statements(replies: list[str]) -> list[dict[str, str]]:
    """Statements the judge marked unsupported (verdict 0), with its reasons."""
    out = []
    for text in replies:
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            continue
        for s in data.get("statements", []) if isinstance(data, dict) else []:
            if isinstance(s, dict) and s.get("verdict") == 0:
                out.append({"statement": s.get("statement", ""), "reason": s.get("reason", "")})
    return out


def latest(results_dir: Path, name: str) -> Path:
    """The latest result file of the main configuration (same-day reruns included;
    pilots and tagged variants do not match)."""
    path = latest_result(results_dir, name)
    if path is None:
        raise SystemExit(f"no results/<date>_{name}.json")
    return path


def markdown(result: dict[str, Any]) -> str:
    lines = [f"# Judge agreement with the labels (dev, {result['date']})", "",
             f"Labels: `{result['config']['labels_file']}`; Faithfulness counted as faithful "
             f"from {result['config']['faithful_threshold']}.", "",
             "| Comparison | n | Agree | Raw | Kappa |",
             "| :--- | ---: | ---: | ---: | ---: |"]  # fmt: skip
    for name, m in result["agreement"].items():
        lines.append(f"| {name} | {m['n']} | {m['counts']} | {m['raw']} | {m['kappa']} |")
    lines += ["", "## Disagreements", ""]
    for d in result["disagreements"]:
        lines += [f"### {d['id']}: {d['measure']} (label {d['label']}, judge {d['judge']})", "",
                  "Answer:", "", *[f"> {x}" for x in d["answer"].splitlines()], "",
                  "Judge:", "", *[f"- {r}" for r in d["reasons"]], ""]  # fmt: skip
    return "\n".join(lines) + "\n"


async def run(split: str) -> int:
    settings = get_settings()
    labels_file_name = labels_file(split)
    labels_path = settings.data_dir / "golden_set" / labels_file_name
    with labels_path.open(encoding="utf-8-sig", newline="") as fh:
        labels = {r["id"]: r for r in csv.DictReader(fh, delimiter=";")}
    empty = [i for i, r in labels.items()
             if not r["faithful"].strip() or not r["correct"].strip()
             or (r["verdict_scopes"] and not r["verdict"].strip())]  # fmt: skip
    if empty:
        raise SystemExit(f"{labels_file_name}: labels missing for {empty}")
    gen_file = latest(settings.results_dir, f"generation_{split}")
    cor_file = latest(settings.results_dir, f"correctness_{split}")
    generation = {
        g["id"]: g for g in json.loads(gen_file.read_text(encoding="utf-8"))["per_question"]
    }
    correctness = {
        c["id"]: c for c in json.loads(cor_file.read_text(encoding="utf-8"))["per_question"]
    }

    faithful_h, faithful_j, correct_h, correct_j, verdict_h, verdict_j = [], [], [], [], [], []
    disagreements: list[dict[str, Any]] = []
    for qid, lab in labels.items():
        g, c = generation[qid], correctness[qid]
        judge_faithful = "1" if g["faithfulness"] >= FAITHFUL_THRESHOLD else "0"
        faithful_h.append(lab["faithful"].strip())
        faithful_j.append(judge_faithful)
        if faithful_h[-1] != judge_faithful:
            disagreements.append({"id": qid, "measure": "faithful", "label": faithful_h[-1],
                                  "judge": f"{judge_faithful} (Faithfulness "
                                           f"{round(g['faithfulness'], 3)})",
                                  "answer": g["answer"], "contexts": g["contexts"],
                                  "question": g["question"], "reasons": []})  # fmt: skip
        if "correctness" in c:
            judge_correct = "1" if c["correctness"]["correct"] else "0"
            correct_h.append(lab["correct"].strip())
            correct_j.append(judge_correct)
            if correct_h[-1] != judge_correct:
                points = c["correctness"]["points"]
                shown = [p for p in points if p["status"] != "covered"] or points
                disagreements.append({
                    "id": qid, "measure": "correct", "label": correct_h[-1],
                    "judge": f"{judge_correct} ({c['correctness']['covered_share']} of points "
                             f"covered)", "answer": g["answer"],
                    "reasons": [f"{p['status']}: {p['point']} ({p.get('reason', '')})"
                                for p in shown]})  # fmt: skip
        if lab["verdict_scopes"] and "verdict" in c:
            human = parse_human_verdict(lab["verdict"])
            judge = c["verdict"]["extracted"] or {}
            for scope in c["verdict"]["expected"]:
                verdict_h.append(human.get(scope, "MISSING"))
                verdict_j.append(judge.get(scope, "UNREADABLE"))
                if verdict_h[-1] != verdict_j[-1]:
                    disagreements.append({
                        "id": qid, "measure": f"verdict ({scope})", "label": verdict_h[-1],
                        "judge": verdict_j[-1], "answer": g["answer"],
                        "reasons": [c["verdict"].get("reason") or "(no reason)"]})  # fmt: skip

    # Reasons behind the Faithfulness scores in disagreement (cached judge replies).
    faith_rows = [d for d in disagreements if d["measure"] == "faithful"]
    client = client_from_settings(run=f"agreement_{split}")
    try:
        for d in faith_rows:
            judge = RecordingLLM(client, model=settings.judge_model,
                                 temperature=settings.llm_temperature,
                                 reasoning_effort=settings.llm_reasoning_effort)  # fmt: skip
            judge.replies = []
            sample = SingleTurnSample(user_input=d["question"], response=d["answer"],
                                      retrieved_contexts=d["contexts"])  # fmt: skip
            await Faithfulness(llm=judge).single_turn_ascore(sample)
            d["reasons"] = [f"unsupported: {s['statement']} ({s['reason']})"
                            for s in unsupported_statements(judge.replies)] or \
                ["(no statement marked unsupported)"]  # fmt: skip
    finally:
        await client.aclose()
    for d in faith_rows:
        del d["contexts"], d["question"]

    result: dict[str, Any] = {
        "date": date.today().isoformat(), "name": f"agreement_{split}",
        "config": {"labels_file": f"data/golden_set/{labels_file_name}",
                   "answers_file": gen_file.name,
                   "correctness_file": cor_file.name, "judge_model": settings.judge_model,
                   "faithful_threshold": FAITHFUL_THRESHOLD},
        "cost": {"total_usd": round(client.usage.cost_usd, 5), "calls": client.usage.calls,
                 "cached_calls": client.usage.cached},
        "agreement": {"faithful": agreement(faithful_h, faithful_j),
                      "correct (factual)": agreement(correct_h, correct_j),
                      "verdict (per scope)": agreement(verdict_h, verdict_j)},
        "disagreements": disagreements,
    }  # fmt: skip
    print(markdown(result))
    print(f"cost ${result['cost']['total_usd']} ({result['cost']['calls']} calls, "
          f"{result['cost']['cached_calls']} cached)")  # fmt: skip
    path = write_result(settings.results_dir, result)
    path.with_suffix(".md").write_text(markdown(result), encoding="utf-8")
    logger.info("result written to %s", path)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    add_split_argument(parser)
    args = parser.parse_args()
    logging.basicConfig(level=get_settings().log_level, format="%(levelname)-7s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return asyncio.run(run(args.split))


if __name__ == "__main__":
    sys.exit(main())
