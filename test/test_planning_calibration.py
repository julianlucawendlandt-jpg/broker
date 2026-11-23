"""Experiment planning v1, section 6: the forecast against simulation (CA-01 to CA-06).

The calibration itself is the script `python -m analysis.planning.calibrate`, which can run for
hours; the gate test runs its gate suite (CA-01 to CA-03) into a temporary folder and checks
the table it writes. The report suite (CA-04 to CA-06) only records, so it has no test of its
own beyond the smoke test, which runs one task of every check at toy sizes.

The gate is marked `slow`: `pytest -m slow test/test_planning_calibration.py`.
"""
from __future__ import annotations

import csv
import json
import math

import pytest

from analysis.planning import calibrate


def _table(path: str) -> list[dict[str, str]]:
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


@pytest.mark.slow
def test_ca01_to_ca03_gate(tmp_path):
    out = str(tmp_path)
    assert calibrate.main(["--suite", "gate", "--out", out]) in (0, 1)
    rows = _table(f"{out}/calibration.tsv")
    gate = [r for r in rows if r["gate"] == "TRUE"]
    assert sorted({r["check"] for r in gate}) == ["CA-01", "CA-02", "CA-03"]
    assert len(gate) == len(calibrate.CA01) + 2 * len(calibrate.PAIRS) * len(calibrate.TARGETS)
    with open(f"{out}/calibration.json", encoding="utf-8") as fh:
        assert json.load(fh)["tau"] == calibrate.TAU
    failed = [(r["check"], r["cell"], r["diff"]) for r in gate if r["passed"] != "TRUE"]
    assert failed == []


def test_calibration_smoke(tmp_path, monkeypatch):
    """Every check's task at toy sizes, in this process, and the files they make."""
    original = calibrate.cell_scenario

    def small(beta: float, depth_spread: float, **changes):
        return original(beta, depth_spread, **{**changes, "n_units": 100,
                                               "reads_per_library": 2e4})

    monkeypatch.setattr(calibrate, "cell_scenario", small)
    monkeypatch.setattr(calibrate, "N_SIM", 2)
    monkeypatch.setattr(calibrate, "N_DATASETS", 2)
    tasks = [(calibrate.ca01, calibrate.CA01[0]), (calibrate.ca02, (20.0, 1.0, 0.6)),
             (calibrate.ca04, (math.inf, 0.0, 0.3)), (calibrate.ca05, (20.0,)),
             (calibrate.ca06, (2.0,))]
    rows = [row for task in tasks for row in calibrate._call(task)]
    assert [r["check"] for r in rows] == ["CA-01", "CA-02", "CA-03", "CA-04", "CA-05", "CA-05",
                                          "CA-05", "CA-06"]
    assert [r["R"] for r in rows if r["check"] == "CA-05"] == [2, 3, 4]
    assert all(r["seed_root"] == f"{calibrate.SEED}/{r['check']}/{r['cell']}"
               for r in rows if r["check"] != "CA-03")
    tsv, manifest = calibrate.write(rows, str(tmp_path), ["--suite", "all"])
    table = _table(tsv)
    assert list(table[0]) == list(calibrate.COLUMNS) and len(table) == len(rows)
    with open(manifest, encoding="utf-8") as fh:
        assert {"core_version", "git_commit", "tau", "command"} <= set(json.load(fh))
