"""Build the corpus with one command: data/raw/ -> parsed, masked documents -> chunks.

Usage (repository root, virtual environment active):
    python scripts/build_corpus.py                    # run every stage that is out of date
    python scripts/build_corpus.py --record           # also record the chunking run
    python scripts/build_corpus.py --from parse       # force parse and every stage after it
    python scripts/build_corpus.py --only chunk       # force one stage (or several)
    python scripts/build_corpus.py --dry-run          # show what would run

Stages, in order (each one is its own script, run as a separate process):
    download  scripts/download_corpus.py     data/raw/regulations/
    generate  scripts/generate_synthetic.py  data/raw/{policies,logs,register}/, data/ground_truth/
    parse     scripts/parse_corpus.py        data/processed/parsed/
    chunk     scripts/chunk_corpus.py        data/processed/chunks/structure_semantic/
                                             (baseline: chunk_corpus.py --strategies recursive)

A stage is out of date when its output is missing or older than its input, or when its
output folder holds files of documents no longer in the corpus (they are deleted by the
parse step); once a stage runs, every later stage runs too. Measurements are separate
(scripts/measure/).
"""

import argparse
import subprocess
import sys
from collections.abc import Callable, Iterable
from pathlib import Path

from reglens.config import Settings, get_settings
from reglens.corpus.sources import download_targets, load_corpus
from reglens.ingestion.chunking import MAIN_STRATEGY
from reglens.ingestion.inventory import expected_documents, stale_files
from reglens.ingestion.parse_synthetic import REGISTER_FILE

STAGES = ["download", "generate", "parse", "chunk"]
SCRIPTS = {
    "download": "download_corpus.py",
    "generate": "generate_synthetic.py",
    "parse": "parse_corpus.py",
    "chunk": "chunk_corpus.py",
}


def _newest(paths: Iterable[Path]) -> float:
    return max((p.stat().st_mtime for p in paths), default=0.0)


def _oldest(paths: Iterable[Path]) -> float:
    return min((p.stat().st_mtime for p in paths), default=0.0)


def _files(folder: Path, pattern: str) -> list[Path]:
    return sorted(folder.glob(pattern)) if folder.exists() else []


def out_of_date(settings: Settings) -> dict[str, Callable[[], bool]]:
    """One check per stage: True when the stage must run."""
    raw, processed = settings.raw_dir, settings.processed_dir
    corpus = load_corpus(settings.sources_file)

    def download() -> bool:
        return any(not t.path.exists() for t in download_targets(corpus, raw))

    def generate() -> bool:
        return not (_files(raw / "policies", "POL-*.md") and (raw / "logs").exists()
                    and (raw / "register" / REGISTER_FILE).exists()
                    and (settings.ground_truth_dir / "register.json").exists())  # fmt: skip

    def complete(folder: Path, pattern: str) -> bool:
        """Every document of the corpus has a file in `folder`, and nothing else does."""
        stems = {p.stem for p in _files(folder, pattern)}
        expected = expected_documents(corpus, raw)
        return expected <= stems and not stale_files(folder, pattern, expected)

    def parse() -> bool:
        outputs = _files(processed / "parsed", "*.json")
        inputs = [p for p in raw.rglob("*") if p.is_file()]
        stale = not complete(processed / "parsed", "*.json")
        return stale or _newest(inputs) > _oldest(outputs)

    def chunk() -> bool:
        # only the main strategy: the recursive baseline is rebuilt on request
        # (chunk_corpus.py --strategies recursive)
        folder = processed / "chunks" / MAIN_STRATEGY
        if not complete(folder, "*.jsonl"):
            return True
        return _oldest(_files(folder, "*.jsonl")) < _newest(_files(processed / "parsed", "*.json"))

    return {"download": download, "generate": generate, "parse": parse, "chunk": chunk}


def main() -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--from", dest="start", choices=STAGES, help="force this stage and later")
    group.add_argument("--only", nargs="+", choices=STAGES, help="force only these stages")
    parser.add_argument("--record", action="store_true", help="record the chunking run")
    parser.add_argument("--dry-run", action="store_true", help="show the plan, run nothing")
    args = parser.parse_args()

    checks = out_of_date(settings)
    scripts_dir = Path(__file__).parent
    forced = set(args.only or (STAGES[STAGES.index(args.start) :] if args.start else []))
    running = False  # once a stage runs, every later stage runs too (without --only)
    for stage in STAGES:
        if args.only:
            run = stage in forced
        else:
            run = running or stage in forced or checks[stage]()
            running = running or run
        if not run:
            print(f"[{stage}] up to date")
            continue
        command = [sys.executable, str(scripts_dir / SCRIPTS[stage])]
        if args.record and stage == "chunk":
            command.append("--record")
        print(f"[{stage}] {' '.join(command[1:])}", flush=True)
        if args.dry_run:
            continue
        code = subprocess.run(command, check=False).returncode
        if code != 0:
            print(f"[{stage}] failed (exit code {code}): later stages not run")
            return code
    return 0


if __name__ == "__main__":
    sys.exit(main())
