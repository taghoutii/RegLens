"""Writing experiment results: one JSON file per run.

A result file is evidence, so it is never overwritten: a second run of the same
experiment on the same day gets `_2`, then `_3`, ...
"""

import argparse
import json
import re
import statistics
from collections.abc import Sequence
from pathlib import Path
from typing import Any

# Golden-set splits: dev (tuning allowed) is the default of every evaluation script; test
# is run only once the test questions exist and tuning is over.
SPLITS = ("dev", "test")
DEFAULT_SPLIT = "dev"


def timing_stats(values: Sequence[float], digits: int = 1) -> dict[str, float | None]:
    """Median, P95, max and n of measured times. P95 = inclusive 20-quantile, so never above
    the maximum; with fewer than two values, the value itself (None when there is none)."""
    if len(values) < 2:
        v = round(values[0], digits) if values else None
        return {"median": v, "p95": v, "max": v, "n": len(values)}
    return {"median": round(statistics.median(values), digits),
            "p95": round(statistics.quantiles(values, n=20, method="inclusive")[-1], digits),
            "max": round(max(values), digits), "n": len(values)}  # fmt: skip


def add_split_argument(parser: argparse.ArgumentParser) -> None:
    """The --split option shared by the evaluation scripts (default: dev)."""
    parser.add_argument("--split", choices=SPLITS, default=DEFAULT_SPLIT,
                        help="golden-set split to evaluate (default: dev)")  # fmt: skip


def new_result_path(results_dir: Path, day: str, name: str) -> Path:
    """`<day>_<name>.json`, or `<day>_<name>_<n>.json` if that name is already used."""
    results_dir.mkdir(parents=True, exist_ok=True)
    file, n = f"{day}_{name}.json", 2
    while (results_dir / file).exists():
        file = f"{day}_{name}_{n}.json"
        n += 1
    return results_dir / file


def latest_result(results_dir: Path, name: str) -> Path | None:
    """The newest `<day>_<name>.json`, a same-day rerun `<day>_<name>_<n>.json` included
    (newest = latest day, then highest n). Other names (`<name>_pilot`, a tagged variant
    `<name>_<tag>`) do not match."""
    pattern = re.compile(rf"(\d{{4}}-\d{{2}}-\d{{2}})_{re.escape(name)}(?:_(\d+))?\.json")
    found = []
    for path in results_dir.glob(f"*_{name}*.json"):
        match = pattern.fullmatch(path.name)
        if match:
            found.append(((match.group(1), int(match.group(2) or 1)), path))
    return max(found)[1] if found else None


def write_result(results_dir: Path, result: dict[str, Any]) -> Path:
    """Write `result` (which has "date" and "name") to a new file; return its path."""
    path = new_result_path(results_dir, result["date"], result["name"])
    path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path
