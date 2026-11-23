"""Experiment planning v1, section 4: what a scenario is and the template it builds (SC-01 to
SC-14). core.types (Scenario, PlanSpec, InvalidPlan) and core.scenario."""
from __future__ import annotations

import dataclasses
import math
import pickle

import numpy as np
import pytest

from core import planner, scenario, simulate
from core.types import (MAX_PLAN_ROWS, AnalysisSpec, Design, InvalidPlan, PlanSpec, Scenario,
                        content_hash, flagged_count)

P = 4


def small(**changes) -> Scenario:
    fields = {"n_units": 400, "n_bins": P, "n_replicates": 3, "reads_per_library": 4e5,
              "depth_spread": 1.0, "beta": 50.0, "prevalence": 0.1}
    return Scenario(**{**fields, **changes})


def _violations(make, **changes) -> tuple[str, ...]:
    with pytest.raises(InvalidPlan) as err:
        make(**changes)
    return err.value.violations


# --- SC-01 to SC-04: validation ----------------------------------------------------------------

@pytest.mark.parametrize("field, value", [
    ("n_units", 9), ("n_units", 2.5), ("n_units", 400.0), ("n_bins", 1), ("n_bins", 65),
    ("n_bins", "four"), ("n_replicates", 1), ("reads_per_library", 0.0),
    ("reads_per_library", -1.0), ("reads_per_library", math.inf),
    ("reads_per_library", math.nan), ("depth_spread", -0.1), ("depth_spread", 3.1),
    ("beta", 0.0), ("beta", -1.0), ("beta", math.nan), ("prevalence", 0.001),
    ("prevalence", 0.999), ("prevalence", 0.0), ("baseline", (1.0, 1.0, 1.0)),
    ("baseline", (1.0, 0.0, 1.0, 1.0)), ("baseline", (1.0, -1.0, 1.0, 1.0)),
    ("n_folds", 1), ("n_folds", 51), ("seed", -1), ("seed", 2 ** 63), ("n_replicates", True)])
def test_sc01_each_invalid_scenario_field(field, value):
    violations = _violations(small, **{field: value})
    assert len(violations) == 1
    assert violations[0].startswith(f"{field}: ")


def test_sc01_every_problem_listed_and_the_limits_accepted():
    violations = _violations(small, n_bins=1, n_replicates=1, depth_spread=4.0, beta=0.0,
                             n_folds=1)
    assert [v.split(":")[0] for v in violations] == [
        "n_folds", "n_bins", "n_replicates", "depth_spread", "beta"]
    s = small(beta=math.inf, depth_spread=0.0, n_units=10, n_folds=5)
    assert math.isinf(s.beta) and s.depth_spread == 0.0
    small(prevalence=0.0025)                                    # flags 1 of 400
    small(prevalence=0.9975)                                    # flags 399 of 400
    small(reads_per_library=0.5)                                # > 0 is enough


def test_flagged_count_rounds_half_up():
    assert [flagged_count(10, p) for p in (0.25, 0.35, 0.05)] == [3, 4, 1]


def test_invalid_plan_survives_pickling():
    """docs/PLANNING_SPEC_CHANGES.md, PS-03."""
    err = InvalidPlan(["n_bins: must be an integer in 2 .. 64, got 1", "beta: required"])
    back = pickle.loads(pickle.dumps(err))
    assert type(back) is InvalidPlan
    assert (back.violations, str(back)) == (err.violations, str(err))


def test_sc01_values_are_normalised():
    s = small(reads_per_library=400000, beta=np.float64(50))
    assert type(s.reads_per_library) is float
    assert type(s.beta) is float
    assert s.content_hash == small().content_hash


@pytest.mark.parametrize("field, value", [
    ("effect", 0.0), ("effect", -1.0), ("effect", math.nan), ("effect", math.inf),
    ("alpha", 0.0), ("alpha", 0.5), ("power_target", 0.05), ("power_target", 1.0),
    ("design_space", {"replicates": (1,), "depth_multipliers": (1.0,)}),
    ("design_space", {"replicates": (1, 2), "depth_multipliers": (1.0,)}),
    ("design_space", {"replicates": (2,), "depth_multipliers": (1.0, 0.0)}),
    ("design_space", {"replicates": (2,)}),
    ("prices", {"per_library": -1.0, "per_million_reads": 0.0}),
    ("n_sim", -1), ("n_sim", 1.0), ("seed", -1)])
def test_sc02_each_invalid_plan_spec_field(field, value):
    violations = _violations(PlanSpec, **{"effect": 0.4, field: value})
    assert len(violations) == 1
    assert violations[0].startswith(field)


def test_sc02_every_problem_listed():
    violations = _violations(
        PlanSpec, effect=math.nan, alpha=0.0, power_target=1.0,
        design_space={"replicates": (1,), "depth_multipliers": (0.0,)},
        prices={"per_library": -1.0, "per_million_reads": 0.0}, n_sim=-1)
    assert [v.split(":")[0] for v in violations] == [
        "effect", "alpha", "power_target", "design_space.replicates",
        "design_space.depth_multipliers", "prices.per_library", "n_sim"]
    spec = PlanSpec(effect=0.4)
    assert spec.design_space == {"replicates": (2, 3, 4),
                                 "depth_multipliers": (0.5, 1.0, 2.0, 4.0)}
    assert spec.prices == {"per_library": 0.0, "per_million_reads": 0.0}
    given = PlanSpec(effect=0.4, design_space={"replicates": [2, 3, 4],
                                               "depth_multipliers": [0.5, 1, 2, 4]},
                     prices={"per_library": 0, "per_million_reads": 0})
    assert given.content_hash == spec.content_hash


def test_sc03_size_limit():
    assert MAX_PLAN_ROWS == 5_000_000
    violations = _violations(small, n_units=1_666_667, n_bins=3)          # 5,000,001 rows
    assert len(violations) == 1 and violations[0].startswith("size: ")
    assert "1666667" in violations[0] and "5000001" in violations[0] and str(MAX_PLAN_ROWS) in violations[0]
    assert small(n_units=1_250_000, n_bins=4).n_units * 4 == MAX_PLAN_ROWS


def test_sc04_baseline_normalisation():
    s = small(n_bins=3, baseline=(1, 1, 2))
    assert s.baseline == (0.25, 0.25, 0.5)
    assert s.content_hash == small(n_bins=3, baseline=(0.25, 0.25, 0.5)).content_hash
    assert small().baseline is None
    assert scenario.bin_shares(small()).tolist() == [0.25] * 4


# --- SC-05 to SC-13: the template --------------------------------------------------------------

def test_sc05_template_structure():
    s = small()
    t = scenario.build(s)
    assert len(t.units) == s.n_units
    assert {(u.length, u.anchor) for u in t.units} == {(P, 0)}
    assert [r.id for r in t.replicates] == ["R1", "R2", "R3"]
    assert {r.kind for r in t.replicates} == {"INDEPENDENT"}
    assert t.channels == ("main",)
    assert set(t.covariates) == {scenario.COVARIATE} == {"bin"}
    assert set(t.hypotheses) == {scenario.HYPOTHESIS} == {"flag"}
    assert not t.has_strata and len(t.mechanistic) == 0


def test_sc06_ids_and_groups():
    s = small(n_units=1003, n_folds=7)
    t = scenario.build(s)
    ids = [u.id for u in t.units]
    assert ids == sorted(ids) == list(scenario.unit_ids(s))
    sizes = np.unique([u.group for u in t.units], return_counts=True)[1]
    assert len(sizes) == 7 and sizes.max() - sizes.min() <= 1
    assert [u.group for u in t.units] == list(scenario.groups(s))


def test_sc07_flag_assignment():
    s = small()
    flags = scenario.flagged(s)
    assert flags.sum() == round(0.1 * 400) == flagged_count(400, 0.1)
    assert np.array_equal(flags, scenario.flagged(small()))
    assert not np.array_equal(flags, scenario.flagged(small(seed=1)))
    for change in ({"depth_spread": 2.0}, {"beta": math.inf}, {"reads_per_library": 1e3}):
        assert np.array_equal(flags, scenario.flagged(small(**change))), change


@pytest.mark.parametrize("reads, spread, units", [(4e5, 1.0, 400), (1e3, 2.0, 400),
                                                    (123457.0, 0.5, 37), (7.0, 3.0, 10)])
def test_sc08_depths_sum_exactly(reads, spread, units):
    depths = scenario.unit_depths(small(reads_per_library=reads, depth_spread=spread,
                                        n_units=units))
    assert depths.dtype == np.int64 and depths.sum() == round(reads)


def test_sc08_depth_distribution():
    even = scenario.unit_depths(small(depth_spread=0.0, reads_per_library=400_399.0))
    assert np.abs(even - 400_399 / 400).max() < 1
    s = small(n_units=50_000, depth_spread=1.0, reads_per_library=2.5e8)
    depths = scenario.unit_depths(s)
    assert abs(np.std(np.log(depths)) - 1.0) < 0.01
    assert abs(depths.mean() - 2.5e8 / 50_000) <= 1e-3 * 2.5e8 / 50_000
    other = scenario.unit_depths(dataclasses.replace(s, seed=7))
    assert np.array_equal(np.sort(depths), np.sort(other))
    assert not np.array_equal(depths, other)


def _largest_remainder(n: int, q: np.ndarray) -> list[int]:
    """Reference rounding, one unit at a time: floors, then +1 for the largest remainders, ties
    to the lower bin."""
    exact = [n * x for x in q]
    out = [math.floor(e) for e in exact]
    order = sorted(range(len(q)), key=lambda b: (-(exact[b] - out[b]), b))
    for b in order[:n - sum(out)]:
        out[b] += 1
    return out


@pytest.mark.parametrize("baseline", [None, (1.0, 2.0, 3.0, 4.0), (0.05, 0.05, 0.6, 0.3)])
def test_sc09_counts(baseline):
    s = small(n_units=60, reads_per_library=4321.0, baseline=baseline)
    t = scenario.build(s)
    depths, q = scenario.unit_depths(s), scenario.bin_shares(s)
    for r in t.independent:
        assert all(np.array_equal(a, b) for a, b in zip(t.counts[(r, "main")],
                                                         t.counts[("R1", "main")], strict=True))
    for k, y in enumerate(t.counts[("R1", "main")]):
        assert y.sum() == depths[k]
        assert y.tolist() == _largest_remainder(int(depths[k]), q), k


def test_sc09_ties_go_to_the_lower_bin():
    assert scenario.largest_remainder(np.full((1, 4), 7 / 4), np.array([7])).tolist() == [
        [2, 2, 2, 1]]


def test_sc10_feature_encoding():
    s = small()
    t, flags = scenario.build(s), scenario.flagged(small())
    cov, hyp = t.covariates["bin"], t.hypotheses["flag"]
    assert (cov.kind, cov.levels, cov.n_columns) == ("CATEGORICAL", P, P)
    assert (hyp.kind, hyp.levels, hyp.n_columns) == ("CATEGORICAL", P, P)
    assert all(v.tolist() == [0, 1, 2, 3] for v in cov.values)
    for v, f in zip(hyp.values, flags, strict=True):
        assert v.tolist() == ([0, 1, 2, 3] if f else [-1] * P)


def test_sc11_baseline_without_fitting():
    s = small(baseline=(1.0, 2.0, 3.0, 4.0))
    t = scenario.build(s)
    q = scenario.bin_shares(s)
    fit = scenario.baseline_fit(t, q)
    probs = fit.position_probs(t, [u.id for u in t.units])
    assert max(np.abs(p - q).max() for p in probs.values()) < 1e-12
    assert (fit.model.covariates, fit.model.hypotheses) == (("bin",), ())
    assert fit.info["iterations"] == 0 and fit.info["converged"] is True


def test_sc12_trend_plant():
    for n in (2, 3, 4, 9):
        tr = scenario.trend(n, 0.7)
        assert abs(tr.sum()) < 1e-12
        assert np.allclose(np.diff(tr), np.diff(tr)[0], rtol=0, atol=1e-12)
        assert abs(tr[-1] - tr[0] - 0.7) < 1e-12
        assert np.abs(tr - 0.7 * scenario.trend(n, 1.0)).max() < 1e-15
    assert scenario.trend(2, 0.7).tolist() == [-0.35, 0.35]
    s = small(baseline=(1.0, 2.0, 3.0, 4.0))
    t, q, flags = scenario.build(s), scenario.bin_shares(s), scenario.flagged(s)
    eta0 = {u.id: np.log(q) for u in t.units}
    p = simulate.profile(simulate.planted_eta(eta0, t, [("flag", scenario.trend(P, 0.7))]))
    for u, f in zip(t.units, flags, strict=True):
        if f:
            assert abs(math.log(p[u.id][-1] / p[u.id][0]) - math.log(q[-1] / q[0]) - 0.7) < 1e-12
        else:
            assert np.abs(p[u.id] - q).max() < 1e-12


def test_sc13_determinism():
    np.random.seed(1)
    first = scenario.build(small())
    np.random.seed(2)
    np.random.standard_normal(100)
    assert scenario.build(small()).content_hash == first.content_hash
    assert scenario.build(small(seed=3)).content_hash != first.content_hash
    assert content_hash(first.provenance) == content_hash(
        {"source": "core.scenario", "scenario": small().content_hash})


# --- SC-14: the template feeds the analysis ----------------------------------------------------

@pytest.mark.slow
def test_sc14_template_feeds_the_analysis():
    s = small()
    t = scenario.build(s)
    plant = scenario.trend(P, 0.5)
    spec = AnalysisSpec(hypotheses=("flag",), baseline_covariates=("bin",),
                        plants={"flag": {"flag": plant}}, n_perm=9, n_sim=5, n_boot=20,
                        depth_fractions=(1.0,))
    pre = planner.check_preconditions(t, spec)
    assert {task: pre[(task, "flag")].action for task in ("T4", "T5", "T6", "T7")} == {
        "T4": "RUN", "T5": "RUN", "T6": "RUN", "T7": "RUN"}
    base = scenario.baseline_fit(t, scenario.bin_shares(s))
    data = simulate.simulate(t, base, [("flag", plant)], s.beta, Design(R=2, m=1.0), seed=0)
    rs = planner.run(data, spec)
    assert rs.outcomes[("T10", "flag")].status == "RAN"
    assert rs.outcomes[("T4", "flag")].status == "RAN"
