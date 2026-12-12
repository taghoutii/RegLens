"""Result files are evidence: a second run never overwrites the first."""

import argparse
from pathlib import Path

import pytest

from reglens.evaluation.results import add_split_argument, latest_result, write_result


def test_same_day_runs_get_new_files(tmp_path: Path) -> None:
    first = write_result(tmp_path, {"date": "2026-01-01", "name": "x", "v": 1})
    second = write_result(tmp_path, {"date": "2026-01-01", "name": "x", "v": 2})
    third = write_result(tmp_path, {"date": "2026-01-01", "name": "x", "v": 3})
    assert [first.name, second.name, third.name] == [
        "2026-01-01_x.json", "2026-01-01_x_2.json", "2026-01-01_x_3.json",
    ]  # fmt: skip
    assert '"v": 1' in first.read_text(encoding="utf-8")


def test_the_latest_result_includes_same_day_reruns_and_skips_variants(tmp_path: Path) -> None:
    for name in [
        "2026-01-01_gen_dev.json",
        "2026-01-02_gen_dev.json",
        "2026-01-02_gen_dev_2.json",
        "2026-01-02_gen_dev_10.json",
        "2026-01-03_gen_dev_pilot.json",
        "2026-01-03_gen_dev_citations.json",
    ]:
        (tmp_path / name).write_text("{}", encoding="utf-8")  # fmt: skip
    # _10 is newer than _2 (numeric order); a pilot or a tagged variant is not a main run
    latest = latest_result(tmp_path, "gen_dev")
    assert latest is not None and latest.name == "2026-01-02_gen_dev_10.json"
    assert latest_result(tmp_path, "other") is None


def test_the_evaluation_split_defaults_to_dev_and_accepts_only_dev_or_test() -> None:
    parser = argparse.ArgumentParser()
    add_split_argument(parser)
    assert parser.parse_args([]).split == "dev"
    assert parser.parse_args(["--split", "test"]).split == "test"
    with pytest.raises(SystemExit):
        parser.parse_args(["--split", "train"])
