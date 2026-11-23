"""Data module, Layers 4 and 5: specs and export (SP, EX)."""
from __future__ import annotations

import math

import numpy as np
import pytest

import data_inputs as di
from core.types import (Design, Dispersion, InvalidSpec, NullResult, PairGain, PowerResult,
                        ResultSet, TaskOutcome, TransferResult, UnitGain, Verdict)
from data import assemble, export, manifest, specs
from data.adapters import ribo
from data.contracts import ContractViolation


@pytest.fixture
def tiny(tmp_path):
    m = manifest.load(di.tiny_ribo(str(tmp_path)))
    return m, assemble.build(m)


def _specs(m, b, **analysis):
    return specs.build(b.dataset, b.catalog, ribo.ANALYSIS_DEFAULTS, {**m.analysis, **analysis})


# --- Layer 4: specs ----------------------------------------------------------------------------


def test_sp01_tiny_ribo_spec(tiny):
    m, b = tiny
    (s,) = _specs(m, b)
    assert s.hypotheses == ("AUG", "SW")
    assert dict(s.bundles) == {"AUG": ("start", "m3", "p4", "kozak"), "SW": ("sw",)}
    assert s.baseline_covariates == ("dist_aug", "dist_5p")
    assert s.strata == "dist"
    assert s.n_folds == 2
    assert (s.n_perm, s.min_total) == (3, 1)
    assert (s.n_sim, s.n_boot, s.bin_widths, s.depth_fractions) == (2, 5, (1,), (1.0,))
    assert s.prior_sd == 1.0 and s.alpha == 0.05


def test_sp02_groups(tiny):
    m, b = tiny
    out = _specs(m, b, hypotheses=["SW", "ST", "UORF", "AUG"])
    assert [(s.strata, s.hypotheses) for s in out] == [
        ("dist", ("SW", "AUG")), ("dist_gc", ("ST",)), ("dist", ("UORF",))]
    assert out[2].baseline_covariates == ("dist_aug", "dist_5p", "start", "m3", "p4", "kozak")
    assert out[0].baseline_covariates == out[1].baseline_covariates == ("dist_aug", "dist_5p")


def test_sp03_unknown_names(tiny):
    m, b = tiny
    with pytest.raises(InvalidSpec) as err:
        _specs(m, b, hypotheses=["XYZ"])
    text = str(err.value)
    assert "XYZ" in text
    for name in ("S1", "S3", "S5", "SW", "AUG", "UORF", "ST", "ST_paired", "ST_dG"):
        assert name in text
    with pytest.raises(InvalidSpec, match="n_permutations"):
        _specs(m, b, n_permutations=9)
    with pytest.raises(InvalidSpec, match="bundles"):          # derived from the catalog (DS-09)
        _specs(m, b, bundles={})


def test_sp04_spec_ids(tiny, tmp_path):
    m, b = tiny
    m2 = manifest.load(di.tiny_ribo(str(tmp_path / "again")))
    b2 = assemble.build(m2)
    assert specs.spec_id(_specs(m, b)[0]) == specs.spec_id(_specs(m2, b2)[0])
    three = _specs(m, b, hypotheses=["SW", "ST", "UORF", "AUG"])
    ids = [specs.spec_id(s) for s in three]
    assert len(set(ids)) == 3 and all(len(i) == 12 for i in ids)
    assert ids[0] == three[0].content_hash[:12]


def test_sp05_aug_plant(tiny):
    m, b = tiny
    (s,) = _specs(m, b)
    plant = s.plants["AUG"]
    assert dict(plant) == {"start": (0.0,) * 10, "m3": (0.0,) * 4, "p4": (0.0,) * 4,
                           "kozak": (0.5, 0.0, -0.5)}
    by_name = {h.name: h for h in b.catalog}
    sw = by_name["SW"].plant(b.dataset, 0.5)["sw"]
    np.testing.assert_array_equal(s.plants["SW"]["sw"], sw)


def test_sp06_n_folds_none_is_the_number_of_groups(tiny):
    # Added (DS-01): None is read as the number of groups.
    m, b = tiny
    out = specs.build(b.dataset, b.catalog, {**ribo.ANALYSIS_DEFAULTS, "n_folds": None},
                      m.analysis)
    assert out[0].n_folds == 2


# --- Layer 5: export ---------------------------------------------------------------------------


def test_ex01_fmt():
    assert export.fmt(None) == ""
    assert export.fmt(True) == "TRUE" and export.fmt(np.bool_(False)) == "FALSE"
    assert export.fmt(3) == "3" and export.fmt(np.int64(3)) == "3"
    assert export.fmt(0.1 + 0.2) == "0.30000000000000004"
    assert export.fmt(np.float64(0.25)) == "0.25"
    assert export.fmt(math.inf) == "inf" and export.fmt(-math.inf) == "-inf"
    assert export.fmt(math.nan) == "nan"
    assert export.fmt(frozenset({"B", "A"})) == "A;B"
    assert export.fmt(("C_a", "C_0")) == "C_a;C_0"
    with pytest.raises(ContractViolation):
        export.fmt("a\tb")


def _rs(*outcomes):
    return ResultSet(provenance={"dataset": "d"}, outcomes={(o.task, o.hypothesis): o
                                                           for o in outcomes})


AUG_VERDICT = Verdict(label="RECOVERABLE", reason=None,
                      modifiers=frozenset({"TRANSFER_IMPRECISE", "MULTINOMIAL_COMPATIBLE"}),
                      evidence={"g_rw": 0.01, "ci_rw": (0.001, 0.02), "p": 0.01, "power": 0.9,
                                "power_source": "SIMULATION", "beta": math.inf})


def test_ex02_verdict_row():
    rs = _rs(TaskOutcome("T10", "AUG", "RAN", AUG_VERDICT))
    assert export.verdict_rows(rs, "tiny_ribo", "abc123def456") == [
        ("tiny_ribo", "abc123def456", "AUG", "RECOVERABLE", "",
         "MULTINOMIAL_COMPATIBLE;TRANSFER_IMPRECISE", "0.01", "0.001", "0.02", "0.01", "0.9",
         "SIMULATION", "inf")]


MIXED = (TaskOutcome("T1", None, "RAN", {}), TaskOutcome("T3", None, "SKIPPED",
                                                         reason="NO_CROSS_PAIR"),
         TaskOutcome("T6", "AUG", "FAILED", reason="ValueError: x"),
         TaskOutcome("T7", "AUG", "SKIPPED", reason="NO_DISPERSION"),
         TaskOutcome("T10", "AUG", "RAN", AUG_VERDICT))


def test_ex03_tasks():
    rows = export.task_rows(_rs(*MIXED), "d", "s")
    assert rows == [("d", "s", "T1", "", "RAN", ""), ("d", "s", "T3", "", "SKIPPED",
                                                       "NO_CROSS_PAIR"),
                    ("d", "s", "T6", "AUG", "FAILED", "ValueError: x"),
                    ("d", "s", "T7", "AUG", "SKIPPED", "NO_DISPERSION"),
                    ("d", "s", "T10", "AUG", "RAN", "")]


def test_ex04_only_ran_outcomes_give_rows():
    t = export.tables(_rs(*MIXED), "d", "s")
    assert t["power"] == [] and t["forecast"] == [] and t["dispersion"] == []
    assert len(t["verdicts"]) == 1 and len(t["tasks"]) == 5


def test_ex05_null_row():
    rs = _rs(TaskOutcome("T5", "AUG", "RAN", NullResult(g_obs=2.5, g_null=(1.0, 2.0, 3.0), p=0.5,
                                                         stratum="dist")))
    assert export.null_rows(rs, "d", "s") == [("d", "s", "AUG", "dist", "2.5", "2.0", "1.0", "3",
                                               "0.5")]
    one = _rs(TaskOutcome("T5", "AUG", "RAN", NullResult(2.5, (1.0,), 1.0, None)))
    assert export.null_rows(one, "d", "s")[0][6] == ""


def _pair(train, test):
    gains = (UnitGain(pair=(train, test), unit="u1", fold=0, gain=0.1, reads=5),
             UnitGain(pair=(train, test), unit="u2", fold=1, gain=0.2, reads=5))
    return PairGain(train=train, test=test, cross=train != test, unit_gains=gains, g_rw=0.15,
                    g_eu=0.14)


def test_ex06_transfer_rows():
    pairs = tuple(_pair(a, b) for a in ("R1", "R2") for b in ("R1", "R2"))
    tr = TransferResult(hypothesis="AUG", per_pair=pairs, g_rw=0.2, g_eu=0.19, ci_rw=(0.1, 0.3),
                        ci_eu=(0.09, 0.29), transfer_consistent="TRUE", n_units=2)
    rows = export.transfer_rows(_rs(TaskOutcome("T4", "AUG", "RAN", tr)), "d", "s")
    assert len(rows) == 5
    assert [r[3:6] for r in rows[:4]] == [("R1", "R1", "FALSE"), ("R1", "R2", "TRUE"),
                                          ("R2", "R1", "TRUE"), ("R2", "R2", "FALSE")]
    assert all(r[8:10] == ("", "") for r in rows[:4])
    assert rows[4] == ("d", "s", "AUG", "CROSS", "CROSS", "TRUE", "0.2", "0.19", "0.1", "0.3",
                       "2")


def test_ex07_write_and_read(tmp_path):
    rs = _rs(*MIXED,
             TaskOutcome("T3", None, "RAN", Dispersion(50.0, (30.0, math.inf), False, 4)),
             TaskOutcome("T7", "SW", "RAN", PowerResult(0.5, Design(R=2, m=1.0), 50.0, 0.4,
                                                        (0.2, 0.6), 0.01, 10)))
    tables = export.tables(rs, "d", "s")
    export.write(tables, str(tmp_path))
    back = export.read(str(tmp_path))
    assert set(back) == set(export.SCHEMAS)
    for name, rows in tables.items():
        header, read_rows = back[name]
        assert header == ("dataset", "spec_id", *export.SCHEMAS[name])
        assert read_rows == rows
    assert back["dispersion"][1] == [("d", "s", "50.0", "30.0", "inf", "FALSE", "4")]
    assert (tmp_path / "tasks.tsv").read_bytes().count(b"\r") == 0


def test_ex08_run_record_is_what_write_run_record_writes(tiny, tmp_path):
    import json

    m, b = tiny
    built = _specs(m, b)
    results = [ResultSet(provenance={"dataset": b.dataset.content_hash, "beta": math.inf},
                         outcomes={})]
    path = export.write_run_record(str(tmp_path), m, b, built, results, build_hit=False)
    with open(path, encoding="utf-8") as fh:
        written = json.load(fh)
    assert written == export.run_record(m, b, built, results, build_hit=False)
    assert written["results"][specs.spec_id(built[0])]["beta"] == "inf"


# --- Experiment planning v1: the analysis tables are untouched (DP-10) -------------------------

def test_dp10_analysis_schemas_unchanged():
    import planning_snapshots as snap
    before = snap.load("export_schemas")
    assert {k: list(v) for k, v in export.SCHEMAS.items()} == before["SCHEMAS"]
    assert {k: list(export.HEADERS[k]) for k in before["HEADERS"]} == before["HEADERS"]
    assert set(export.HEADERS) == set(before["HEADERS"]) | set(export.PLAN_SCHEMAS)


def test_dp10_run_tables_byte_identical():
    import planning_snapshots as snap
    assert snap.run_tables_text() == snap.load("run_tables")
