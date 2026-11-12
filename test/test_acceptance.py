"""Acceptance tests AC-01 to AC-07: end to end through planner.run on data from the
independent test generator. Default spec: alpha 0.05, power_target 0.8, delta_star 0.5,
stratum zone, n_perm 99, n_sim 100 (inputs.spec)."""
from __future__ import annotations

import inspect
import math

import numpy as np
import pytest

import inputs
from core import forecast, planner, power
from core import types as t

pytestmark = pytest.mark.slow
H = "pause"


def _label(rs, h=H):
    return rs.outcomes[("T10", h)].value.label


def test_ac01_planted_effect_is_recoverable():
    for seed in range(20):
        ds, _ = inputs.synthetic(delta=0.5, N=200, U=400, R=2, seed=seed)
        assert _label(planner.run(ds, inputs.spec(seed=seed))) == "RECOVERABLE", f"seed {seed}"


def test_ac02_absent_effect_at_adequate_power():
    labels = [_label(planner.run(inputs.synthetic(delta=0.0, N=200, U=400, R=2, seed=s)[0],
                                 inputs.spec(seed=s))) for s in range(100)]
    assert labels.count("ABSENT_AT_ADEQUATE_POWER") >= 85, labels


def test_ac03_small_shallow_design_is_underpowered():
    labels = [_label(planner.run(inputs.synthetic(delta=0.5, N=5, U=20, R=2, seed=s)[0],
                                 inputs.spec(seed=s))) for s in range(100)]
    assert labels.count("UNDERPOWERED") >= 85, labels


def _beta_spy(monkeypatch, module, name, seen):
    original = getattr(module, name)
    signature = inspect.signature(original)

    def spy(*args, **kwargs):
        seen.append(signature.bind(*args, **kwargs).arguments["beta"])
        return original(*args, **kwargs)

    monkeypatch.setattr(module, name, spy)
    if getattr(planner, name, None) is original:      # imported by name into the planner
        monkeypatch.setattr(planner, name, spy)


def test_ac04_one_beta_flows_from_dispersion_to_forecast_power_and_verdict(monkeypatch):
    seen_forecast, seen_power = [], []
    _beta_spy(monkeypatch, forecast, "forecast", seen_forecast)
    _beta_spy(monkeypatch, power, "estimate", seen_power)
    ds, _ = inputs.synthetic(delta=0.5, N=1000, U=400, R=2, beta=50.0, seed=4)
    rs = planner.run(ds, inputs.spec(seed=4))
    beta = rs.outcomes[("T3", None)].value.beta
    assert math.isfinite(beta)
    assert seen_forecast and set(seen_forecast) == {beta}
    assert seen_power and set(seen_power) == {beta}
    assert rs.outcomes[("T10", H)].value.evidence["beta"] == beta


def _two_rate_dataset():
    """TwoRate occupancy counts only (q = (1/2, 1/2), depth 100, two replicates).

    Assumed mechanistic reference (the spec leaves its form open, test/README.md): a mapping
    with the model, its parameter names, the observed channels and the candidate channels.
    The hypothesis "b" maps to the parameter of the same name.
    """
    gen = np.random.default_rng(5)
    reps = ("R1", "R2")
    return t.ReplicatedCounts(
        replicates=[t.Replicate(id=r, kind="INDEPENDENT", parent=None) for r in reps],
        units=[t.Unit(id="u1", group="g1", length=2, anchor=0)],
        channels=["main"],
        counts={(r, "main"): [gen.multinomial(100, [0.5, 0.5])] for r in reps},
        covariates={}, strata={},
        hypotheses={"b": t.Feature(kind="BINARY", values=[[0, 1]])},
        mechanistic={"two_rate": {"model": inputs.two_rate(), "parameters": ("a", "b"),
                                  "channels": [], "candidates": [inputs.channel(c) for c in
                                                                 ("C_a", "C_ab", "C_0")]}},
        provenance={"source": "test:AC-05"},
    )


def test_ac05_two_rate_is_non_identifiable_and_c_a_ranks_first():
    rs = planner.run(_two_rate_dataset(),
                     inputs.spec(hypotheses=("b",), baseline_covariates=(), strata=None))
    assert _label(rs, "b") == "NON_IDENTIFIABLE"
    ranking = rs.outcomes[("T9", "b")].value.ranking
    assert getattr(ranking[0], "name", ranking[0]) == "C_a"


def test_ac06_one_replicate_is_not_evaluated():
    rs = planner.run(inputs.tiny(replicates=("R1",)), inputs.tiny_spec())
    verdict = rs.outcomes[("T10", "h1")].value
    assert (verdict.label, verdict.reason) == ("NOT_EVALUATED", "NO_CROSS_PAIR")
    expected = {"T1": ("RAN", None), "T2": ("RAN", None), "T10": ("RAN", None),
                "T3": ("SKIPPED", "NO_CROSS_PAIR"), "T4": ("SKIPPED", "NO_CROSS_PAIR"),
                "T5": ("SKIPPED", "NO_CROSS_PAIR"), "T8": ("SKIPPED", "NO_CROSS_PAIR"),
                "T6": ("SKIPPED", "NO_DISPERSION"), "T7": ("SKIPPED", "NO_DISPERSION"),
                "T11": ("SKIPPED", "NO_DISPERSION"), "T9": ("SKIPPED", "NO_MECHANISTIC_MODEL")}
    for task, (status, reason) in expected.items():
        o = rs.outcomes[(task, None if task in ("T1", "T2", "T3", "T8") else "h1")]
        assert (o.status, o.reason) == (status, reason), task


def _renamed_and_reversed(ds):
    rename = {"R1": "A", "R2": "B"}
    order = list(range(len(ds.units)))[::-1]

    def rev(per_unit):
        return [per_unit[k] for k in order]

    return t.ReplicatedCounts(
        replicates=[t.Replicate(id=rename[r.id], kind=r.kind, parent=None) for r in ds.replicates],
        units=rev(list(ds.units)),
        channels=list(ds.channels),
        counts={(rename[r], ch): rev(list(v)) for (r, ch), v in ds.counts.items()},
        covariates={n: t.Feature(kind=f.kind, levels=f.levels, values=rev(list(f.values)))
                    for n, f in ds.covariates.items()},
        strata={n: rev(list(v)) for n, v in ds.strata.items()},
        hypotheses={n: t.Feature(kind=f.kind, values=rev(list(f.values)))
                    for n, f in ds.hypotheses.items()},
        mechanistic={}, provenance=dict(ds.provenance))


def test_ac07_names_and_unit_order_do_not_matter():
    ds, _ = inputs.synthetic(delta=0.5, N=200, U=400, R=2, seed=0)
    a = planner.run(ds, inputs.spec(seed=0))
    b = planner.run(_renamed_and_reversed(ds), inputs.spec(seed=0))
    assert _label(a) == _label(b)
    assert a.outcomes[("T5", H)].value.p == b.outcomes[("T5", H)].value.p
    assert math.isclose(a.outcomes[("T4", H)].value.g_rw, b.outcomes[("T4", H)].value.g_rw,
                        rel_tol=0, abs_tol=1e-12)
