"""Layer 1: core.folds (F-01 to F-04)."""
from __future__ import annotations

from collections import Counter

import pytest

import inputs
from core import folds


def test_f01_group_totals_of_tiny():
    assert folds.group_totals(inputs.tiny()) == {"g1": 16, "g2": 14}


def test_f02_largest_first_into_least_loaded_fold():
    fa = folds.assign({"g1": 10, "g2": 7, "g3": 5, "g4": 4}, 2)
    assert fa.n_folds == 2
    assert {g for g, k in fa.fold_of.items() if k == 0} == {"g1", "g4"}
    assert {g for g, k in fa.fold_of.items() if k == 1} == {"g2", "g3"}


def test_f03_eligible_units():
    assert set(folds.eligible(inputs.tiny(), 7)) == {"u1"}


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_f04_folds_split_disjointly_and_cover_every_eligible_unit(seed):
    ds, _ = inputs.synthetic(N=20, U=60, seed=seed)
    r2 = inputs.counts_of(ds, "R2")
    r2[0] = r2[0] * 0                      # u0000 is empty in R2, hence never eligible
    ds = inputs.with_replicate(ds, "R2", r2)
    fa = folds.assign(folds.group_totals(ds))
    group = {u.id: u.group for u in ds.units}
    min_total = 1
    eligible = set(folds.eligible(ds, min_total))
    assert "u0000" not in eligible and len(eligible) == 59
    for train_rep in ("R1", "R2"):
        tested: Counter[str] = Counter()
        for k in range(fa.n_folds):
            train, test = folds.split(ds, fa, k, train_rep, min_total)
            assert not set(train) & set(test)
            assert not {group[u] for u in train} & {group[u] for u in test}
            tested.update(test)
        assert set(tested) == eligible
        assert set(tested.values()) == {1}
