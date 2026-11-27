"""SC-47: evidence from held-out groups, the UNITS null and Holm's correction.

Units observed once (one replicate), grouped (several units per group), with features that vary
between the units of a group or only between groups. The defaults (REPLICATES, POSITIONS,
NONE) are the original behaviour, which the rest of the suite pins; here: what the options add,
and that a spec not using them keeps its hash.
"""
from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest
from scipy.special import expit

from core import dispersion, nulls, planner, simulate, transfer, verdict
from core.binning import bin_map
from core.folds import assign, group_totals
from core.models import GLM, FitCache
from core.types import (
    AnalysisSpec,
    Feature,
    InvalidSpec,
    NoCrossPair,
    Replicate,
    ReplicatedCounts,
    Unit,
    content_hash,
)

FAIL = 1        # position 0: success, position 1: failure


def two_position(flags) -> Feature:
    """A BINARY feature on the failure position of every unit."""
    return Feature(kind="BINARY", values=tuple(np.array([0, int(f)]) for f in flags))


def runs_dataset(n_groups: int = 150, per_group: int = 3, seed: int = 0) -> ReplicatedCounts:
    """One replicate of single observations (success or failure) of units grouped by n_groups.
    Failure log-odds: -1.5 (+2.0 in hard groups, 40 %) (+0.8 in `tagged` groups, every second)
    (+1.5 for units with `fault`, 30 %). `marker` (no effect) is set in 80 % of the units of
    hard groups and 10 % of the others; `label` (no effect) marks every third group."""
    g = np.random.default_rng(seed)
    units, counts = [], []
    cols: dict[str, list] = {"fault": [], "marker": [], "tagged": [], "label": []}
    for c in range(n_groups):
        hard, tagged, label = g.random() < 0.4, c % 2 == 0, c % 3 == 0
        for r in range(per_group):
            fault, marker = g.random() < 0.3, g.random() < (0.8 if hard else 0.1)
            logit = -1.5 + 2.0 * hard + 0.8 * tagged + 1.5 * fault
            failed = g.random() < expit(logit)
            units.append(Unit(id=f"g{c:03d}u{r}", group=f"g{c:03d}", length=2))
            counts.append(np.array([0, 1] if failed else [1, 0]))
            for name, v in (("fault", fault), ("marker", marker), ("tagged", tagged),
                            ("label", label)):
                cols[name].append(v)
    return ReplicatedCounts(
        replicates=(Replicate("R1"),), units=tuple(units), counts={("R1", "main"): counts},
        covariates={"outcome": Feature(kind="CATEGORICAL", levels=2,
                                       values=tuple(np.array([0, 1]) for _ in units))},
        hypotheses={name: two_position(v) for name, v in cols.items()})


@pytest.fixture(scope="module")
def ds() -> ReplicatedCounts:
    return runs_dataset()


def spec(**kw) -> AnalysisSpec:
    base = {"hypotheses": ("fault",), "baseline_covariates": ("outcome",),
            "evidence": "GROUPS", "null": "UNITS", "n_folds": 5, "n_perm": 19, "n_boot": 20,
            "n_sim": 4, "delta_star": 1.0, "seed": 1}
    return AnalysisSpec(**{**base, **kw})


# --- the spec -----------------------------------------------------------------------------------

def test_defaults_keep_the_spec_hash():
    s = AnalysisSpec(hypotheses=("a",), seed=3)
    old = {f.name: getattr(s, f.name) for f in dataclasses.fields(s)
           if f.name not in ("evidence", "null", "multiplicity")}
    assert s.content_hash == content_hash(old)
    assert dataclasses.replace(s, evidence="GROUPS").content_hash != s.content_hash


@pytest.mark.parametrize("kw, match", [
    ({"evidence": "PAIRS"}, "evidence"), ({"null": "ROWS"}, "null"),
    ({"multiplicity": "BH"}, "multiplicity"),
    ({"null": "UNITS", "strata": "s"}, "POSITIONS null only")])
def test_spec_rejects_unknown_options(kw, match):
    with pytest.raises(InvalidSpec, match=match):
        AnalysisSpec(**kw)


def test_holm():
    adjusted = verdict.holm({"a": 0.01, "b": 0.04, "c": 0.03, "d": 0.5})
    assert adjusted == pytest.approx({"a": 0.04, "c": 0.09, "b": 0.09, "d": 0.5})
    assert verdict.holm({}) == {}


# --- preconditions ------------------------------------------------------------------------------

def test_one_replicate_is_enough_only_for_groups(ds):
    pre = planner.check_preconditions(ds, spec(evidence="REPLICATES", null="POSITIONS"))
    assert pre[("T4", "fault")].reason == "NO_CROSS_PAIR"
    pre = planner.check_preconditions(ds, spec())
    assert pre[("T4", "fault")].action == "RUN" and pre[("T5", "fault")].action == "RUN"
    assert pre[("T3", None)].action == "RUN" and pre[("T7", "fault")].action == "RUN"
    assert pre[("T6", "fault")].reason == pre[("T11", "fault")].reason == "NOT_APPLICABLE"
    assert pre[("T8", None)].reason == "NO_CROSS_PAIR"


def test_shapes_the_options_need(ds):
    units = list(ds.units)
    units[0] = dataclasses.replace(units[0], length=3)
    counts = [np.array([0, 1, 0])] + list(ds.counts[("R1", "main")][1:])
    odd = ReplicatedCounts(replicates=ds.replicates, units=tuple(units),
                           counts={("R1", "main"): counts})
    with pytest.raises(InvalidSpec, match="share length and anchor"):
        planner.check_preconditions(odd, AnalysisSpec(evidence="GROUPS"))
    with pytest.raises(InvalidSpec, match="UNITS null needs every unit"):
        planner.check_preconditions(odd, AnalysisSpec(null="UNITS"))


# --- transfer -----------------------------------------------------------------------------------

def test_transfer_scores_held_out_groups_within_one_replicate(ds):
    base, cand = GLM(("outcome",), []), GLM(("outcome",), ["fault"])
    a, bm = assign(group_totals(ds), 5), bin_map(ds.units, 1)
    with pytest.raises(NoCrossPair):
        transfer.run(ds, "fault", base, cand, FitCache(), a, bm, 1, 0, 0)
    res = transfer.run(ds, "fault", base, cand, FitCache(), a, bm, 1, 50, 0, "GROUPS")
    assert [(p.train, p.test) for p in res.per_pair] == [("R1", "R1")]
    assert res.n_units == len(ds.units) and res.g_rw > 0
    assert res.transfer_consistent == "TRUE"
    assert res.ci_rw[0] <= res.g_rw <= res.ci_rw[1]


def test_bootstrap_resamples_clusters():
    from core.types import UnitGain
    gains = [UnitGain(pair=("R1", "R1"), unit=f"u{k}", fold=0, gain=float(k // 2), reads=1)
             for k in range(10)]
    clusters = {f"u{k}": f"c{k // 2}" for k in range(10)}
    (lo, hi), _ = transfer.bootstrap_ci(gains, 200, 0, clusters)
    assert lo < 2.0 < hi
    # with each cluster's two units moving together, every draw is a mean of cluster values
    (lo_u, hi_u), _ = transfer.bootstrap_ci(gains, 200, 0)
    assert hi - lo >= hi_u - lo_u - 1e-9


# --- the UNITS null -----------------------------------------------------------------------------

def test_units_null_shuffles_within_groups(ds):
    f = ds.feature("fault")
    blocks = nulls.unit_blocks(ds, [f])
    assert blocks.scheme == "UNITS_WITHIN_GROUPS" and 0 < blocks.informative <= 150
    (moved,) = nulls.permute_units([f], blocks, seed=5, j=0)
    for b in blocks:
        assert sorted(int(f.values[k][FAIL]) for k in b) == \
            sorted(int(moved.values[k][FAIL]) for k in b)
    assert any(not np.array_equal(f.values[k], moved.values[k]) for k in range(len(f.values)))


def test_units_null_shuffles_whole_groups_for_a_group_property(ds):
    f = ds.feature("tagged")
    blocks = nulls.unit_blocks(ds, [f])
    assert blocks.scheme == "GROUPS" and blocks.informative == 0
    (moved,) = nulls.permute_units([f], blocks, seed=5, j=0)
    for b in blocks:                       # still constant within every group
        assert len({int(moved.values[k][FAIL]) for k in b}) == 1
    assert sum(int(v[FAIL]) for v in moved.values) % 3 == 0


def test_units_null_ignores_dataset_order(ds):
    f = ds.feature("fault")
    order = np.arange(len(ds.units))[::-1]
    rev = ReplicatedCounts(replicates=ds.replicates, units=tuple(ds.units[k] for k in order),
                           counts={("R1", "main"): [ds.counts[("R1", "main")][k] for k in order]},
                           hypotheses={"fault": Feature(kind="BINARY",
                                                        values=tuple(f.values[k] for k in order))})
    (a,) = nulls.permute_units([f], nulls.unit_blocks(ds, [f]), 3, 1)
    (b,) = nulls.permute_units([rev.feature("fault")],
                               nulls.unit_blocks(rev, [rev.feature("fault")]), 3, 1)
    by_id = {u.id: v for u, v in zip(ds.units, a.values, strict=True)}
    assert all(np.array_equal(by_id[u.id], v) for u, v in zip(rev.units, b.values, strict=True))


# --- dispersion and simulation by group ---------------------------------------------------------

def test_group_dispersion_is_multinomial_with_one_count_per_group():
    units = tuple(Unit(id=f"u{k}", group=f"g{k}", length=2) for k in range(50))
    one = ReplicatedCounts(replicates=(Replicate("R1"),), units=units,
                           counts={("R1", "main"): [np.array([1, 0])] * 50})
    probs = {u.id: np.array([0.5, 0.5]) for u in units}
    d = dispersion.between_groups(one, probs, bin_map(units, 1), 1, 20, 0)
    assert math.isinf(d.beta) and d.multinomial_compatible and d.pairs_used == 0


@pytest.mark.parametrize("beta", [2.0, math.inf])
def test_group_dispersion_recovers_beta(beta):
    units = tuple(Unit(id=f"g{c:03d}u{r}", group=f"g{c:03d}", length=2)
                  for c in range(600) for r in range(4))
    template = ReplicatedCounts(replicates=(Replicate("R1"),), units=units,
                                counts={("R1", "main"): [np.array([1, 0])] * len(units)})
    eta = {u.id: np.log(np.array([0.7, 0.3])) for u in units}
    sim = simulate.simulate_groups(template, eta, [], beta, seed=4)
    probs = {u.id: np.array([0.7, 0.3]) for u in units}
    d = dispersion.between_groups(sim, probs, bin_map(units, 1), 1, 100, 0)
    if math.isinf(beta):
        assert d.beta > 20
    else:
        assert 1.0 < d.beta < 4.0 and d.ci[0] < beta < d.ci[1]


def test_simulation_keeps_the_templates_replicates_and_totals(ds):
    eta = {u.id: np.log(np.array([0.6, 0.4])) for u in ds.units}
    sim = simulate.simulate_groups(ds, eta, [], 3.0, seed=2)
    assert sim.independent == ("R1",)
    assert np.array_equal(sim.totals("R1"), ds.totals("R1"))


# --- the whole analysis -------------------------------------------------------------------------

def test_analysis_runs_on_single_observations(ds):
    res = planner.run(ds, spec(hypotheses=("fault", "tagged"), multiplicity="HOLM"))
    for h in ("fault", "tagged"):
        assert res.outcomes[("T4", h)].status == "RAN"
        assert res.outcomes[("T7", h)].status == "RAN"
    e = res.value("T10", "fault").evidence
    assert e["null_scheme"] == "UNITS_WITHIN_GROUPS" and e["p_adjusted"] >= e["p"]
    assert res.value("T10", "tagged").evidence["null_scheme"] == "GROUPS"
    assert res.value("T5", "tagged").informative_groups == 0
    # SC-48: n_perm 19 over 2 hypotheses could not reach alpha; T5 ran 39
    assert len(res.value("T5", "fault").g_null) == 39


@pytest.mark.parametrize("m, alpha, n_perm, want", [
    (2, 0.05, 19, 39), (6, 0.05, 99, 119), (36, 0.05, 99, 719), (36, 0.05, 999, 999),
    (3, 0.01, 99, 299), (1, 0.05, 9, 19)])
def test_holm_raises_the_permutations_until_alpha_is_reachable(m, alpha, n_perm, want):
    s = spec(hypotheses=tuple(f"h{k}" for k in range(m)), multiplicity="HOLM", alpha=alpha,
             n_perm=n_perm)
    n = planner.permutations(s)
    assert n == want
    assert verdict.holm({f"h{k}": 1 / (n + 1) for k in range(m)})["h0"] <= alpha
    assert planner.permutations(dataclasses.replace(s, multiplicity="NONE")) == n_perm


@pytest.mark.slow
def test_verdicts_on_single_observations():
    """The unit-level fault is recovered; the marker that only follows hard groups is not, even
    though it predicts failure; the group property is recovered by shuffling whole groups.
    (False alarms are a rate, not a single draw: test_units_null_is_calibrated.)"""
    data = runs_dataset(n_groups=200, seed=3)
    res = planner.run(data, spec(hypotheses=("fault", "marker", "tagged"),
                                 multiplicity="HOLM", n_perm=199, n_boot=200, n_sim=40))
    v = {h: res.value("T10", h) for h in ("fault", "marker", "tagged")}
    assert v["fault"].label == "RECOVERABLE", v["fault"]
    assert v["marker"].label != "RECOVERABLE", v["marker"]
    assert res.value("T4", "marker").g_rw > 0           # it does predict failure
    assert v["tagged"].label == "RECOVERABLE", v["tagged"]
    assert v["tagged"].evidence["null_scheme"] == "GROUPS"
    assert res.value("T7", "fault").power > 0.5


@pytest.mark.slow
def test_units_null_is_calibrated():
    """Over 40 datasets, the share of p <= 0.05 stays near 0.05 for a group label without effect
    (GROUPS scheme) and for the marker that follows hard groups without effect
    (UNITS_WITHIN_GROUPS). Bound: at most 6 of 40 each (P(X >= 7) = 0.6 % at a true 5 %). The
    POSITIONS null, which keeps which units carry the marker, rejects it almost always."""
    p: dict[str, list] = {"label": [], "marker": [], "marker_positions": []}
    for s in range(40):
        data = runs_dataset(n_groups=100, seed=100 + s)
        res = planner.run(data, spec(hypotheses=("label", "marker"), n_perm=39, n_boot=0,
                                     n_sim=0))
        p["label"].append(res.value("T5", "label").p)
        p["marker"].append(res.value("T5", "marker").p)
        if s < 10:
            naive = planner.run(data, spec(hypotheses=("marker",), null="POSITIONS", n_perm=39,
                                           n_boot=0, n_sim=0))
            p["marker_positions"].append(naive.value("T5", "marker").p)
    assert sum(x <= 0.05 for x in p["label"]) <= 6, p["label"]
    assert sum(x <= 0.05 for x in p["marker"]) <= 6, p["marker"]
    assert sum(x <= 0.05 for x in p["marker_positions"]) >= 8, p["marker_positions"]
