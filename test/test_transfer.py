"""Layer 3: core.transfer (TR-01 to TR-11).

Tiny with fixed models (candidate Ramp, baseline Uniform), so training is a no-op and only the
evaluation path is exercised.
"""
from __future__ import annotations

import math

import pytest

import inputs
from core import binning, folds, models, transfer
from core import types as t
from inputs import LN2, LN3

TOL = {"rel_tol": 1e-10, "abs_tol": 1e-12}


def _ctx(ds, w=1):
    return {"assignment": folds.assign(folds.group_totals(ds)), "cache": models.FitCache(),
            "bin_map": binning.bin_map(ds.units, w)}


def _pair_gain(pair, w=1, min_total=1, base=None, cand=None):
    ds = inputs.tiny()
    c = _ctx(ds, w)
    return transfer.pair_gain(ds, pair, c["assignment"], base or models.Fixed(inputs.UNIFORM),
                              cand or models.Fixed(inputs.RAMP), c["cache"], c["bin_map"],
                              min_total)


def _gains(pg):
    return {g.unit: g.gain for g in pg.unit_gains}


def _run(ds, base, cand, *, w=1, min_total=1, n_boot=200, seed=0, h="h1"):
    c = _ctx(ds, w)
    return transfer.run(ds, h, base, cand, c["cache"], c["assignment"], c["bin_map"], min_total,
                        n_boot, seed)


def test_tr01_pairs_of_tiny():
    pairs = transfer.pairs(inputs.tiny())
    assert [(p[0], p[1]) for p in pairs] == [("R1", "R1"), ("R1", "R2"), ("R2", "R1"), ("R2", "R2")]
    assert [p[0] != p[1] for p in pairs] == [False, True, True, False]


def test_tr02_pair_gain_r1_to_r2():
    pg = _pair_gain(("R1", "R2"))
    gains = _gains(pg)
    assert math.isclose(gains["u1"], 2 * LN2, **TOL)
    assert math.isclose(gains["u2"], -3 * LN2, **TOL)
    assert math.isclose(pg.g_rw, -LN2 / 14, **TOL)
    assert math.isclose(pg.g_eu, -LN2 / 8, **TOL)
    assert pg.cross


def test_tr03_pair_gain_r2_to_r1_and_headline():
    pg = _pair_gain(("R2", "R1"))
    gains = _gains(pg)
    assert math.isclose(gains["u1"], 0.0, abs_tol=1e-12)
    assert math.isclose(gains["u2"], -2 * LN2, **TOL)
    assert math.isclose(pg.g_rw, -LN2 / 8, **TOL)
    # The spec prints -ln2/16; by its own definition (mean of gain/reads over the entries
    # 0/8 and -2 ln2/8) it is -ln2/8 (docs/SPEC_CHANGES.md).
    assert math.isclose(pg.g_eu, -LN2 / 8, **TOL)
    result = _run(inputs.tiny(), models.Fixed(inputs.UNIFORM), models.Fixed(inputs.RAMP))
    assert math.isclose(result.g_rw, -LN2 / 10, **TOL)
    assert math.isclose(result.g_eu, -LN2 / 8, **TOL)


def test_tr04_pair_gain_width_two():
    pg = _pair_gain(("R1", "R2"), w=2)
    du1, du2 = 6 * LN3 - 8 * LN2, 2 * LN3 - 6 * LN2
    assert math.isclose(pg.g_rw, (du1 + du2) / 14, **TOL)
    assert math.isclose(pg.g_eu, (du1 / 8 + du2 / 6) / 2, **TOL)
    assert math.isclose(pg.g_rw, -0.065368730, abs_tol=5e-10)    # printed value
    assert math.isclose(pg.g_eu, -0.098065524, abs_tol=5e-10)


def test_tr05_min_total_excludes_shallow_units():
    pg = _pair_gain(("R1", "R2"), min_total=7)
    assert [g.unit for g in pg.unit_gains] == ["u1"]
    assert math.isclose(pg.g_rw, LN2 / 4, **TOL)
    assert math.isclose(pg.g_eu, LN2 / 4, **TOL)


def test_tr06_identical_model_keys_give_zero_gain():
    pg = _pair_gain(("R1", "R2"), cand=models.Fixed(inputs.UNIFORM))
    assert all(g.gain == 0.0 for g in pg.unit_gains)


def test_tr07_no_leakage(monkeypatch):
    ds, _ = inputs.synthetic(N=50, U=40, seed=7)
    c = _ctx(ds)
    seen = []
    original = c["cache"].get_or_fit

    def spy(model, view):
        seen.append(view)
        return original(model, view)

    monkeypatch.setattr(c["cache"], "get_or_fit", spy)
    base, cand = models.GLM(["pos"], []), models.GLM(["pos"], ["pause"])
    for pair in (("R1", "R2"), ("R2", "R1")):
        for k in range(c["assignment"].n_folds):
            seen.clear()
            gains = transfer.fold_gains(ds, pair, k, c["assignment"], base, cand, c["cache"],
                                        c["bin_map"], 1)
            _, test_ids = folds.split(ds, c["assignment"], k, pair[0], 1)
            assert seen, "fold_gains did not fetch models from the cache"
            assert {g.unit for g in gains} == set(test_ids)
            for view in seen:
                assert not set(view.unit_ids) & set(test_ids), (pair, k)


def test_tr08_single_scored_unit_has_a_degenerate_interval():
    result = _run(inputs.tiny(), models.Fixed(inputs.UNIFORM), models.Fixed(inputs.RAMP),
                  min_total=7, n_boot=1000)
    assert result.n_units == 1
    lo, hi = result.ci_rw
    assert lo == hi == result.g_rw


# The interval no longer gates consistency (docs/SPEC_CHANGES.md, SC-06).
@pytest.mark.parametrize(("cross", "expected"), [
    ([0.02, 0.03], "TRUE"),
    ([0.02, -0.01], "FALSE"),
    ([0.02, 0.0], "FALSE"),
    ([0.02, math.nan], "NA"),
    ([], "NA"),
])
def test_tr09_consistency_truth_table(cross, expected):
    assert transfer.consistency(cross) == expected


def test_tr10_one_independent_replicate_has_no_cross_pair():
    with pytest.raises(t.NoCrossPair):
        _run(inputs.tiny(replicates=("R1",)), models.Fixed(inputs.UNIFORM),
             models.Fixed(inputs.RAMP))


@pytest.mark.slow
def test_tr11_planted_effect_transfers():
    for seed in range(5):
        ds, _ = inputs.synthetic(delta=0.5, N=200, U=400, R=2, seed=seed)
        result = _run(ds, models.GLM(["pos"], []), models.GLM(["pos"], ["pause"]), seed=seed,
                      h="pause")
        assert result.transfer_consistent == "TRUE", f"seed {seed}"
