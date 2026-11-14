"""Layer 3: core.nulls (N-01 to N-07)."""
from __future__ import annotations

from collections import Counter

import numpy as np
import pytest

import inputs
from core import binning, folds, models, nulls
from core.models.utils import design
from core.models.utils.layout import _IdentityLRU


def _run(ds, h, base, cand, *, stratum="zone", n_perm=19, seed=0, cache=None):
    return nulls.run(ds, h, base, cand, cache or models.FitCache(),
                     folds.assign(folds.group_totals(ds)), binning.bin_map(ds.units, 1), 1,
                     stratum, n_perm, seed)


def test_n01_permutation_groups():
    ds = inputs.tiny()
    groups = nulls.permutation_groups(ds, "zone")
    assert [[list(g) for g in unit] for unit in groups] == [[[0, 1], [2, 3]], [[0, 1], [2, 3]]]
    unstratified = nulls.permutation_groups(ds, None)
    assert [[list(g) for g in unit] for unit in unstratified] == [[[0, 1, 2, 3]], [[0, 1, 2, 3]]]


@pytest.mark.parametrize(("nulls_", "p"), [((0.1, 0.6, 0.7), 0.75),
                                           ((0.1, 0.2, 0.3), 0.25),
                                           ((0.5, 0.6, 0.7), 1.0)])
def test_n02_p_value(nulls_, p):
    assert nulls.p_value(0.5, np.array(nulls_)) == p


def test_n03_permutation_preserves_values_within_groups():
    ds, _ = inputs.synthetic(U=30, seed=3)
    feature = ds.hypotheses["pause"]
    groups = nulls.permutation_groups(ds, "zone")
    for j in range(100):
        permuted = nulls.permute_feature(feature, groups, seed=3, j=j)
        for before, after, unit_groups in zip(feature.values, permuted.values, groups,
                                              strict=True):
            for g in unit_groups:
                g = np.asarray(g)
                assert Counter(np.asarray(before)[g].tolist()) == \
                    Counter(np.asarray(after)[g].tolist())


def test_n04_constant_labels_within_strata_give_p_one():
    ds = inputs.tiny()
    result = _run(ds, "h1", models.GLM(["pos"], []), models.GLM(["pos"], ["h1"]))
    assert len(result.g_null) == 19
    assert all(g == result.g_obs for g in result.g_null)
    assert result.p == 1.0


def test_n05_baseline_fitted_once_per_fold_and_training_replicate(monkeypatch):
    ds, _ = inputs.synthetic(N=50, U=50, seed=5)
    base, cand = models.GLM(["pos"], []), models.GLM(["pos"], ["pause"])
    fitted_by = []
    original_fit = models.GLM.fit

    def counting_fit(self, view):
        fitted_by.append(self)
        return original_fit(self, view)

    monkeypatch.setattr(models.GLM, "fit", counting_fit)
    _run(ds, "pause", base, cand, n_perm=20)
    base_fits = sum(m is base for m in fitted_by)
    candidate_fits = len(fitted_by) - base_fits
    assert base_fits == 10, f"baseline fitted {base_fits} times, expected 5 folds x 2 replicates"
    assert candidate_fits == 10 * 21, f"candidate fitted {candidate_fits} times"


@pytest.mark.slow
def test_n06_stratified_null_is_exact():
    rejections = 0
    for seed in range(200):
        ds, _ = inputs.synthetic(delta=0.0, N=200, U=200, R=2, seed=seed)
        result = _run(ds, "pause", models.GLM(["pos"], []), models.GLM(["pos"], ["pause"]),
                      n_perm=99, seed=seed)
        rejections += result.p <= 0.05
    assert rejections <= 24, f"p <= 0.05 in {rejections} of 200 seeds"


def test_n07_permutations_release_their_design_matrices(monkeypatch):
    """SC-33: after the run the design memo holds only designs of the dataset's own features."""
    ds, _ = inputs.synthetic(N=50, U=50, seed=7)
    memo = _IdentityLRU(256)
    monkeypatch.setattr(design, "_DESIGNS", memo)
    _run(ds, "pause", models.GLM(["pos"], []), models.GLM(["pos"], ["pause"]), n_perm=5)
    own = {id(f) for f in (*ds.covariates.values(), *ds.hypotheses.values())}
    assert len(memo) > 0
    assert all(set(key[1]) <= own for key in memo._d)
