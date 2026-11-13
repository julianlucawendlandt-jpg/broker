"""Core change request CR-2: hypothesis bundles and plants (CR2-01 to CR2-06).

A hypothesis may name several component features tested together (`AnalysisSpec.bundles`), with
the effect power simulates given per component (`AnalysisSpec.plants`). See docs/SPEC_CHANGES.md,
SC-08, for the amendments to the data spec's CR-2 tests.
"""
from __future__ import annotations

import numpy as np
import pytest

import inputs
from core import forecast, models, nulls, planner, resolution
from core import types as t

AUG_LIKE = ("start", "m3", "p4", "kozak")
U1 = {"start": [2, -1, 0, 9], "m3": [-1, 0, 3, -1], "p4": [1, 2, -1, 3], "kozak": [0, 2, 1, -1]}
U2 = {"start": [-1, -1, -1, -1], "m3": [1, 1, 1, 1], "p4": [-1, -1, -1, -1],
      "kozak": [-1, -1, -1, -1]}
LEVELS = {"start": 10, "m3": 4, "p4": 4, "kozak": 3}


def _blocks_dataset() -> t.ReplicatedCounts:
    """Tiny with four categorical features of 10, 4, 4 and 3 levels (the AUG block layout)."""
    fields = inputs.tiny_fields(("R1", "R2"))
    fields["hypotheses"] = {**fields["hypotheses"],
                            **{name: t.Feature(kind="CATEGORICAL", levels=LEVELS[name],
                                               values=[U1[name], U2[name]])
                               for name in AUG_LIKE}}
    return t.ReplicatedCounts(**fields)


def _small_synthetic(seed: int = 1) -> t.ReplicatedCounts:
    """Synthetic(N = 100, U = 50) with a three-level null feature `noise` added."""
    ds, _ = inputs.synthetic(N=100, U=50, seed=seed)
    gen = np.random.default_rng(99)
    noise = t.Feature(kind="CATEGORICAL", levels=3,
                      values=[gen.integers(0, 3, size=u.length) for u in ds.units])
    return t.ReplicatedCounts(replicates=ds.replicates, units=ds.units, counts=ds.counts,
                              channels=ds.channels, covariates=ds.covariates, strata=ds.strata,
                              hypotheses={**ds.hypotheses, "noise": noise},
                              provenance=ds.provenance)


def _fast_spec(**overrides):
    return inputs.spec(**{"bin_widths": (1,), "depth_fractions": (1.0,), "n_perm": 19,
                          "n_boot": 20, "n_sim": 10, **overrides})


def test_cr2_01_missing_component_and_foreign_plant():
    ds = _blocks_dataset()
    spec = inputs.tiny_spec(hypotheses=("B",), bundles={"B": ("start", "lost")})
    with pytest.raises(t.InvalidSpec, match="'lost' \\(component of 'B'\\)"):
        planner.check_preconditions(ds, spec)
    with pytest.raises(t.InvalidSpec, match="m3"):
        inputs.tiny_spec(hypotheses=("B",), bundles={"B": ("start",)},
                         plants={"B": {"m3": (1.0, 0.0, 0.0, 0.0)}})
    # Added (SC-08): a plant whose length does not match its feature is rejected before any
    # task runs.
    spec = inputs.tiny_spec(hypotheses=("B",), bundles={"B": AUG_LIKE},
                            plants={"B": {"kozak": (0.5, -0.5)}})
    with pytest.raises(t.InvalidSpec, match="'kozak' has 2 values, the feature 3 columns"):
        planner.check_preconditions(ds, spec)


def test_cr2_02_bundle_design_matrix_blocks():
    # Amended (SC-08): a neutral fixture with TinyRibo's block layout; the TinyRibo version of
    # this check is in the data module's tests.
    ds = _blocks_dataset()
    dm = models.design_matrix(ds, ["u1", "u2"], [], list(AUG_LIKE))
    assert {k: (v.start, v.stop) for k, v in dm.blocks.items()} == {
        "start": (0, 10), "m3": (10, 14), "p4": (14, 18), "kozak": (18, 21)}
    X = dm.X.toarray()
    assert X.shape == (8, 21)
    assert set(np.flatnonzero(X[0])) == {2, 14 + 1, 18 + 0}
    assert set(np.flatnonzero(X[1])) == {10 + 0, 14 + 2, 18 + 2}
    assert set(np.flatnonzero(X[3])) == {9, 14 + 3}
    assert set(np.flatnonzero(X[4])) == {10 + 1}
    cand = planner._Context(ds, inputs.tiny_spec(hypotheses=("AUG",),
                                                 bundles={"AUG": AUG_LIKE}), {}).models("AUG")[1]
    assert tuple(cand.hypotheses) == AUG_LIKE


def test_cr2_03_joint_permutation():
    ds = _blocks_dataset()
    groups = nulls.permutation_groups(ds, "zone")
    features = [ds.feature(c) for c in AUG_LIKE]
    # A label feature with a distinct value per position recovers the permutation applied.
    label = t.Feature(kind="CATEGORICAL", levels=4, values=[[0, 1, 2, 3], [0, 1, 2, 3]])
    for j in range(6):
        permuted = nulls.permute_features([label, *features], groups, seed=5, j=j)
        assert permuted[0] == nulls.permute_feature(label, groups, seed=5, j=j)
        for k in range(len(ds.units)):
            order = np.asarray(permuted[0].values[k])
            for f, g in zip(features, permuted[1:], strict=True):
                np.testing.assert_array_equal(g.values[k], np.asarray(f.values[k])[order])
            for g in groups[k]:
                assert sorted(order[g]) == sorted(g)


def test_cr2_04_one_component_bundle_forecast_equals_single_feature():
    ds, _ = inputs.synthetic(N=100, U=50, seed=1)
    single = _fast_spec()
    bundled = _fast_spec(hypotheses=("P",), bundles={"P": ("pause",)},
                         plants={"P": {"pause": (0.5,)}})
    base = resolution.pooled_baseline(ds, models.GLM(("pos",), [], 1.0), models.FitCache())
    design = t.Design(R=2, m=1.0)
    a = forecast.forecast(ds, base, "pause", 0.5, 20.0, design, "loglik", 0.05)
    b = forecast.forecast(ds, base, "P", 0.5, 20.0, design, "loglik", 0.05,
                          components=bundled.components("P"),
                          plant=planner.plant(ds, bundled, "P"))
    assert a == b
    assert planner.plant(ds, single, "pause").keys() == {"pause"}
    np.testing.assert_array_equal(planner.plant(ds, single, "pause")["pause"], [0.5])


def test_cr2_05_bundle_without_plant_is_not_simulated():
    ds = _small_synthetic()
    spec = _fast_spec(hypotheses=("B", "noise", "N3"),
                      bundles={"B": ("pause", "noise"), "N3": ("noise",)},
                      plants={"N3": {"noise": (0, 0.5, 0)}})
    pre = planner.check_preconditions(ds, spec)
    for h in ("B", "noise"):        # a bundle, and a single multi-column feature (SC-08)
        assert pre[("T6", h)] == planner._skip("NO_PLANT")
        assert pre[("T7", h)] == planner._skip("NO_PLANT")
    assert pre[("T6", "N3")] == planner.RUN and pre[("T7", "N3")] == planner.RUN
    rs = planner.run(ds, _fast_spec(hypotheses=("B",), n_perm=9,
                                    bundles={"B": ("pause", "noise")}))
    for task in ("T6", "T7", "T11"):
        assert rs.outcomes[(task, "B")].status == "SKIPPED"
        assert rs.outcomes[(task, "B")].reason == "NO_PLANT"
    p = rs.value("T5", "B").p
    assert p > 0.05                 # n_perm = 9 gives p >= 0.1
    v = rs.value("T10", "B")
    assert v.label == "UNDERPOWERED" and "POWER_UNKNOWN" in v.modifiers
    assert v.evidence["power"] is None


def _same(a: t.ResultSet, b: t.ResultSet, ha: str, hb: str, tasks: tuple) -> None:
    for task in tasks:
        oa, ob = a.outcomes[(task, ha)], b.outcomes[(task, hb)]
        assert oa.status == ob.status == "RAN", (task, oa.reason, ob.reason)
        va, vb = oa.value, ob.value
        if task == "T4":
            assert (va.per_pair, va.g_rw, va.g_eu, va.ci_rw, va.ci_eu, va.transfer_consistent,
                    va.n_units) == (vb.per_pair, vb.g_rw, vb.g_eu, vb.ci_rw, vb.ci_eu,
                                    vb.transfer_consistent, vb.n_units), task
        else:
            assert va == vb, task


@pytest.mark.slow
def test_cr2_06_one_component_bundle_runs_like_the_feature():
    # Amended (SC-08): the bundle is named "pause" like its feature, because every task's seed
    # is derived from the hypothesis name; a bundle named "P" draws other random numbers.
    ds, _ = inputs.synthetic(delta=0.5, N=100, U=50, seed=1)
    single = planner.run(ds, _fast_spec())
    bundled = planner.run(ds, _fast_spec(bundles={"pause": ("pause",)},
                                         plants={"pause": {"pause": (0.5,)}}))
    _same(single, bundled, "pause", "pause", ("T4", "T5", "T6", "T7", "T10"))
    # Under another name the seed-free results still agree: point estimates and the forecast.
    renamed = planner.run(ds, _fast_spec(hypotheses=("P",), bundles={"P": ("pause",)},
                                         plants={"P": {"pause": (0.5,)}}))
    assert renamed.value("T6", "P") == single.value("T6", "pause")
    assert renamed.value("T4", "P").per_pair == single.value("T4", "pause").per_pair
    assert renamed.value("T5", "P").g_obs == single.value("T5", "pause").g_obs
