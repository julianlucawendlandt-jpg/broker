"""Experiment planning v1, DP-08: `python -m data.plan PLAN.toml --out DIR [--overwrite]`."""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from data import plan, plans
from data_inputs import PLAN_FILE

FILES = {"plan_summary.tsv", "plan_designs.tsv", "plan_assumptions.tsv", "plan.json"}


def _plan_file(folder, text: str = PLAN_FILE) -> str:
    path = folder / "plan.toml"
    path.write_text(text, encoding="utf-8")
    return str(path)


def _contents(folder) -> dict[str, bytes]:
    return {name: (folder / name).read_bytes() for name in os.listdir(folder)}


def test_dp08_writes_the_tables_and_the_record(tmp_path, capsys):
    path = _plan_file(tmp_path)
    assert plan.main([path, "--out", str(tmp_path / "a")]) == 0
    assert set(os.listdir(tmp_path / "a")) == FILES
    assert sorted(capsys.readouterr().out.split()) == sorted(
        str(tmp_path / "a" / name) for name in FILES)
    record = json.loads((tmp_path / "a" / "plan.json").read_text(encoding="utf-8"))
    req = plans.load(path)
    assert record["plan_id"] == plans.plan_id(req)
    assert {"data_version", "core_version"} <= set(record)
    assert record["request"]["sources"]["scenario.beta"] == "preset:placeholder"
    assert record["request"]["scenario"]["n_units"] == 400
    assert record["provenance"]["scenario"] == req.scenario.content_hash
    assert plan.main([path, "--out", str(tmp_path / "b")]) == 0
    assert _contents(tmp_path / "a") == _contents(tmp_path / "b")


def test_dp08_refuses_a_non_empty_folder(tmp_path, capsys):
    path = _plan_file(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    (out / "keep.txt").write_text("x", encoding="utf-8")
    assert plan.main([path, "--out", str(out)]) == 2
    assert "not empty" in capsys.readouterr().err
    assert os.listdir(out) == ["keep.txt"]
    assert plan.main([path, "--out", str(out), "--overwrite"]) == 0
    assert set(os.listdir(out)) == FILES | {"keep.txt"}


@pytest.mark.parametrize("old, new, expected", [
    ('preset = "placeholder"\n', "", ("scenario.beta: required without a preset",
                                     "scenario.depth_spread: required without a preset")),
    ("n_bins = 4", "n_bins = 1", ("scenario.n_bins: must be",)),
    ("n_bins = 4", "n_bins = 4.0", ("scenario.n_bins: must be an integer",))])
def test_dp08_invalid_plan(tmp_path, capsys, old, new, expected):
    assert old in PLAN_FILE
    path = _plan_file(tmp_path, PLAN_FILE.replace(old, new))
    out = tmp_path / "out"
    assert plan.main([path, "--out", str(out)]) == 2
    err = capsys.readouterr().err
    assert err.startswith("error: invalid plan\n")
    assert all(line in err for line in expected), err
    assert not out.exists()


def test_dp08_module_entry_point(tmp_path):
    path = _plan_file(tmp_path)
    src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
    done = subprocess.run([sys.executable, "-m", "data.plan", path, "--out",
                           str(tmp_path / "out")], cwd=src, capture_output=True, text=True,
                          check=False)
    assert done.returncode == 0, done.stderr
    assert set(os.listdir(tmp_path / "out")) == FILES
