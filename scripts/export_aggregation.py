"""Project the records into the committed file the aggregation route queries.

Usage (repository root, virtual environment active):
    python scripts/export_aggregation.py          # ground_truth -> processed/aggregation.json
    python scripts/export_aggregation.py --check  # fail if the file is missing or stale

Reads data/ground_truth/ (incidents, register, policies) and writes only the columns in
`reglens.aggregation.COLUMNS`. Everything else — `contact`, `pii`, `secrets`, free text — is
dropped here and never written down.

This step exists because `data/ground_truth/**` is not in git, and for a good reason: it
holds the planted personal data the PII guard is measured against. A route that read it at
runtime would answer on a developer's machine and nowhere else. The projection is committed
instead, so CI and the container have the records, and "no personal data in here" is
something a reviewer can check in the diff rather than take on trust.

Rerun it after regenerating the synthetic corpus; --check is what CI runs to notice that
nobody did.
"""

import argparse
import json
import logging
import sys

from reglens.aggregation import COLUMNS, FORBIDDEN, export, export_path, project
from reglens.config import get_settings

logger = logging.getLogger("reglens.scripts.export_aggregation")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true",
                        help="do not write: exit 1 if the export is missing or stale")  # fmt: skip
    args = parser.parse_args()
    settings = get_settings()
    logging.basicConfig(level=settings.log_level, format="%(levelname)-7s %(message)s")
    source, out = settings.ground_truth_dir, export_path(settings.data_dir)

    if not source.is_dir():
        logger.error("no %s: run scripts/generate_synthetic.py first", source)
        return 1

    fresh = project(source)
    # A forbidden column reaching the projection means COLUMNS and FORBIDDEN disagree, which
    # is the one mistake this script must never commit to a file.
    for record, rows in fresh.items():
        leaked = {c for row in rows for c in row} & set(FORBIDDEN.get(record, ()))
        if leaked:
            logger.error("%s would export forbidden columns: %s", record, sorted(leaked))
            return 1

    if args.check:
        if not out.exists():
            logger.error("%s is missing: run this script without --check", out)
            return 1
        current = json.loads(out.read_text(encoding="utf-8"))
        if current != fresh:
            logger.error("%s is out of date: rerun this script and commit it", out)
            return 1
        logger.info("%s is up to date", out)
        return 0

    counts = export(source, out)
    logger.info("wrote %s: %s", out, ", ".join(f"{r} {n}" for r, n in sorted(counts.items())))
    logger.info("columns: %s", ", ".join(f"{r} {len(c)}" for r, c in sorted(COLUMNS.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
