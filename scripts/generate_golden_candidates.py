"""Draft single-hop regulation questions with Ragas, for the owner to choose from.

Usage (repository root, virtual environment active):
    python scripts/generate_golden_candidates.py --pilot 5     # 5 questions, then a cost estimate
    python scripts/generate_golden_candidates.py --n 32        # the full run (EN and FR halves)
    python scripts/generate_golden_candidates.py --split test --pilot 5   # test-set candidates

Steps:
  1. take a stratified sample of ~300 regulation chunks of the main strategy (articles
     and annexes, no recitals), in proportion to each (regulation, language) group;
  2. order each language's chunks round-robin over the regulations, so the first
     questions already cover every act;
  3. for each chunk, with the judge model through the shared client: Ragas's NER
     extractor lists its entities, Ragas's single-hop synthesizer matches them to a
     persona and writes a question and a reference answer (in French for French chunks);
  4. append each candidate to data/golden_set/candidates_ragas.jsonl as soon as it exists
     (a rerun skips the chunks already done; LLM answers are also cached), and write the
     run (models, calls, tokens, cost) to results/.
The expected evidence of a candidate is the parent unit of its chunk.

With --split test the sample is drawn with its own seed, every parent unit already used
(evidence of a golden question and the chunk of any dev candidate) is left out, each
article gives at most one candidate, and candidates go to
data/golden_set/candidates_ragas_test.jsonl.
"""

import argparse
import asyncio
import json
import logging
import random
import sys
import time
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

from ragas.dataset_schema import SingleTurnSample
from ragas.testset.graph import KnowledgeGraph, Node, NodeType
from ragas.testset.persona import Persona
from ragas.testset.synthesizers.single_hop.specific import SingleHopSpecificQuerySynthesizer
from ragas.testset.transforms.extractors.llm_based import NERExtractor

from reglens.config import get_settings
from reglens.evaluation import golden_set
from reglens.evaluation.ragas_bridge import RagasLLM
from reglens.evaluation.results import write_result
from reglens.generation.openrouter import BudgetExceededError, LLMError, client_from_settings
from reglens.ingestion.chunking import MAIN_STRATEGY, Chunk, article_number

logger = logging.getLogger("generate_golden_candidates")

SEED = 42  # measurement constant: the sample and Ragas's random choices
TEST_SEED = 43  # measurement constant: the test sample, drawn independently of the dev one
SAMPLE_SIZE = 300
MIN_TOKENS = 80  # shorter chunks rarely hold a full obligation

PERSONAS = {
    "en": [
        Persona(name="Compliance officer", role_description=(
            "Compliance officer at a mid-size EU payment and e-money institution. Asks "
            "precise questions about obligations, deadlines, thresholds and who must do "
            "what, to check that the firm complies.")),
        Persona(name="Internal auditor", role_description=(
            "Internal auditor at a fintech. Checks that controls, documentation and "
            "reporting meet regulatory requirements, and asks what a rule requires as "
            "evidence.")),
    ],
    "fr": [
        Persona(name="French-speaking analyst", role_description=(
            "French-speaking compliance analyst at a Paris-based payment institution. "
            "Asks, in French, what concrete obligations a regulation imposes and when.")),
    ],
}  # fmt: skip
CONTEXT = {
    "en": "The user works in compliance at an EU payment / e-money fintech. Write the "
          "query as such a professional would ask it, in English, without copying the "
          "wording of the text.",
    "fr": "L'utilisateur travaille en conformité dans une fintech de paiement européenne. "
          "Rédige la question et la réponse en français, comme un professionnel la poserait, "
          "sans recopier la formulation du texte.",
}  # fmt: skip


def load_regulation_chunks(folder: Path) -> list[Chunk]:
    chunks = []
    for path in sorted(folder.glob("*.jsonl")):
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                c = Chunk.model_validate_json(line)
                if c.type_doc == "regulations" and "#rct-" not in c.parent_id:
                    chunks.append(c)
    return chunks


def sample_by_act(chunks: list[Chunk], size: int, seed: int) -> list[Chunk]:
    groups: dict[tuple[str, str], list[Chunk]] = defaultdict(list)
    for c in chunks:
        groups[(c.reglement or "", c.langue)].append(c)
    rng = random.Random(seed)
    sample = []
    for key in sorted(groups):
        members = groups[key]
        k = min(len(members), max(1, round(size * len(members) / len(chunks))))
        sample += rng.sample(members, k)
    return sample


def used_parents(golden_dir: Path) -> set[str]:
    """Parent units a test candidate must not reuse: the evidence of every golden question
    and the chunks of the dev candidates."""
    parents: set[str] = set()
    if (golden_dir / "questions.yaml").exists():
        for q in golden_set.load(golden_dir / "questions.yaml"):
            parents |= {e.parent_id for e in q.evidence}
    dev = golden_dir / "candidates_ragas.jsonl"
    if dev.exists():
        for line in dev.read_text(encoding="utf-8").splitlines():
            parents |= {e["parent_id"] for e in json.loads(line)["evidence"]}
    return parents


def round_robin(chunks: list[Chunk], langue: str, seed: int) -> list[Chunk]:
    by_act: dict[str, list[Chunk]] = defaultdict(list)
    for c in chunks:
        if c.langue == langue and c.n_tokens >= MIN_TOKENS:
            by_act[c.reglement or ""].append(c)
    rng = random.Random(seed)
    for members in by_act.values():
        rng.shuffle(members)
    order = []
    while any(by_act.values()):
        for act in sorted(by_act):
            if by_act[act]:
                order.append(by_act[act].pop())
    return order


async def candidate(chunk: Chunk, llm: RagasLLM, index: int,
                    seed: int = SEED) -> dict[str, Any] | None:  # fmt: skip
    node = Node(type=NodeType.CHUNK, properties={"page_content": chunk.embedding_text()})
    name, entities = await NERExtractor(llm=llm).extract(node)
    if not entities:
        return None
    node.properties[name] = entities
    synth = SingleHopSpecificQuerySynthesizer(llm=llm, llm_context=CONTEXT[chunk.langue])
    random.seed(seed + index)  # Ragas picks persona, style and length at random
    scenarios = await synth.generate_scenarios(1, KnowledgeGraph(nodes=[node]),
                                               PERSONAS[chunk.langue])  # fmt: skip
    if not scenarios:
        return None
    scenario = scenarios[0]
    sample = await synth.generate_sample(scenario)
    if not isinstance(sample, SingleTurnSample):
        raise TypeError(f"unexpected Ragas sample {type(sample).__name__}")
    return {
        "chunk_id": chunk.chunk_id, "language": chunk.langue,
        "question": sample.user_input, "reference_answer": sample.reference,
        "evidence": [{"doc_id": chunk.doc_id, "parent_id": chunk.parent_id}],
        "reglement": chunk.reglement, "article": article_number(chunk.parent_id),
        "persona": sample.persona_name, "style": sample.query_style,
        "length": sample.query_length, "term": scenario.term,
    }  # fmt: skip


async def run(args: argparse.Namespace) -> int:
    settings = get_settings()
    test = args.split == "test"
    seed = TEST_SEED if test else SEED
    golden_dir = settings.data_dir / "golden_set"
    chunks = load_regulation_chunks(settings.processed_dir / "chunks" / MAIN_STRATEGY)
    excluded = used_parents(golden_dir) if test else set()
    chunks = [c for c in chunks if c.parent_id not in excluded]
    sample = sample_by_act(chunks, SAMPLE_SIZE, seed)
    target = {"en": (args.pilot + 1) // 2, "fr": args.pilot // 2} if args.pilot else \
        {"en": args.n // 2, "fr": args.n - args.n // 2}  # fmt: skip
    out = golden_dir / ("candidates_ragas_test.jsonl" if test else "candidates_ragas.jsonl")
    done = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines()] \
        if out.exists() else []  # fmt: skip
    seen = {d["chunk_id"] for d in done}
    # test: one candidate per article (a second chunk of the same unit is skipped)
    taken = {e["parent_id"] for d in done for e in d["evidence"]} if test else set()
    client = client_from_settings(run="golden_candidates")
    llm = RagasLLM(client, model=settings.judge_model, temperature=settings.llm_temperature,
                   reasoning_effort=settings.llm_reasoning_effort)  # fmt: skip
    t0, skipped, stopped = time.perf_counter(), 0, None
    produced: list[dict[str, Any]] = []
    try:
        for langue, wanted in target.items():
            have = [d for d in done if d["language"] == langue]
            for i, chunk in enumerate(round_robin(sample, langue, seed)):
                if len(have) >= wanted:
                    break
                if chunk.chunk_id in seen or chunk.parent_id in taken:
                    continue
                item = await candidate(chunk, llm, i, seed)
                if item is None:
                    skipped += 1
                    continue
                if test:
                    taken.add(chunk.parent_id)
                item["id"] = f"cand{'-test' if test else ''}-{langue}-{len(have) + 1:02d}"
                have.append(item)
                produced.append(item)
                out.parent.mkdir(parents=True, exist_ok=True)
                with out.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(item, ensure_ascii=False) + "\n")
                logger.info("%s %s: %s", item["id"], chunk.parent_id, item["question"][:90])
    except (BudgetExceededError, LLMError) as e:
        stopped = str(e)
        logger.error("stopped: %s", e)
    finally:
        await client.aclose()

    u = client.usage
    total = len(produced)
    per_item = u.cost_usd / total if total else None
    print(f"{total} new candidates ({skipped} chunks skipped), {u.calls} calls "
          f"({u.cached} cached), {u.input_tokens} in / {u.output_tokens} out tokens, "
          f"${u.cost_usd:.4f}, {time.perf_counter() - t0:.0f} s")  # fmt: skip
    if args.pilot and per_item is not None:
        print(f"estimate: ${per_item:.4f} per candidate x {args.estimate_for} = "
              f"${per_item * args.estimate_for:.2f}")  # fmt: skip
    write_result(settings.results_dir, {
        "date": date.today().isoformat(),
        "name": f"golden_candidates{'_test' if test else ''}{'_pilot' if args.pilot else ''}",
        "config": {"judge_model": settings.judge_model, "temperature": settings.llm_temperature,
                   "reasoning_effort": settings.llm_reasoning_effort, "seed": seed,
                   "split": args.split, "excluded_parent_units": len(excluded),
                   "sample_size": len(sample), "target": target,
                   "budget_usd": settings.llm_budget_usd},
        "candidates": total, "skipped_chunks": skipped, "calls": u.calls, "cached": u.cached,
        "input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
        "cost_usd": round(u.cost_usd, 5),
        "cost_per_candidate_usd": round(per_item, 5) if per_item else None,
        "seconds": round(time.perf_counter() - t0, 1), "stopped": stopped,
    })  # fmt: skip
    return 1 if stopped else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--pilot", type=int, metavar="N", help="pilot run of N candidates")
    which.add_argument("--n", type=int, help="number of candidates (half EN, half FR)")
    parser.add_argument("--split", choices=["dev", "test"], default="dev",
                        help="test: own seed, used units excluded, own file")  # fmt: skip
    parser.add_argument("--estimate-for", type=int, default=32,
                        help="full-run size used for the pilot's estimate")  # fmt: skip
    args = parser.parse_args()
    logging.basicConfig(level=get_settings().log_level, format="%(levelname)-7s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
