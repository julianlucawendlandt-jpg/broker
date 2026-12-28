"""The split-half construction, where the spec says the easiest wrong answer lives."""
from __future__ import annotations

import numpy as np

from vcclib.index import CellIndex
from vcclib.seeds import SeedPath
from vcclib.splits import (
    depth_quartiles,
    guide_halves,
    ladder_levels,
    nested_subsets,
    stratified_halves,
)


def _pool(index: CellIndex,
          name: str) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """One perturbation's positions and the covariate values of those cells, in order."""
    positions = index.positions(name)
    return (positions, index.guide.of(positions), index.batch.of(positions),
            index.total_umi[positions])


def test_halves_are_disjoint_and_use_every_cell_but_at_most_one(small_index) -> None:
    for name in small_index.perturbations:
        positions, guide, batch, umi = _pool(small_index, name)
        halves = stratified_halves(positions, guide, batch, umi,
                                   SeedPath.root(1).then(phase="t", pert=name))
        halves.check_disjoint()
        assert len(halves.a) == len(halves.b)
        assert 2 * halves.size + halves.discarded == len(positions)
        assert halves.discarded == len(positions) % 2, (
            "stratification must not cost more than the one cell an odd count forces")


def test_the_control_is_split_too(small_index) -> None:
    """Sharing a control mean between the halves is the easiest way to inflate a ceiling.

    The control is a perturbation like any other as far as the split is concerned, so the same
    function must produce two disjoint control halves.
    """
    halves = stratified_halves(*_pool(small_index, small_index.control_label),
                               SeedPath.root(1).then(phase="t", pert="ctrl"))
    halves.check_disjoint()
    assert halves.size > 0
    assert set(halves.a.tolist()).isdisjoint(halves.b.tolist())


#: The marginal imbalance the construction guarantees, as a share of the pool.
#:
#: Perfect marginal balance on all three crossed variables at once is not attainable while the
#: two sides stay equal and at most one cell is discarded: with strata this fine, most hold one
#: or two cells, and each odd stratum's leftover can serve only one variable's balance at a
#: time. Measured over 400 random pools of 100 to 1800 cells, the two-tier rule keeps the worst
#: marginal imbalance to a median of 0.4 % of the pool and a maximum of 4.6 %; dealing the
#: leftovers blindly, as simple alternation does, gives 1.0 % and 7.9 %. Gate G2 is what
#: establishes that the residue does not bias the result: if an omitted or badly served
#: stratification variable confounded the split, the measurable rate under a zero injected
#: effect would exceed 0.05.
MARGINAL_IMBALANCE_SHARE = 0.06


def test_each_stratification_variable_comes_out_nearly_balanced(rng) -> None:
    """The point of stratifying: guide, batch and depth must be nearly even across the halves.

    Over pools the size of the real perturbations, not the tiny fixture: the construction's
    balance comes from having several cells per stratum, and a 24-cell pool crossed into 24
    strata has one cell in each, which is the degenerate case rather than the usual one.
    """
    for trial in range(25):
        n = int(rng.integers(200, 1800))
        positions = np.arange(n)
        guide = rng.integers(0, 2, size=n)
        batch = rng.integers(0, 48, size=n)
        umi = rng.lognormal(10.5, 0.4, size=n)
        halves = stratified_halves(positions, guide, batch, umi,
                                   SeedPath.root(trial).then(phase="t"))
        for name, values in (("guide", guide), ("batch", batch),
                             ("depth", depth_quartiles(umi))):
            width = int(values.max()) + 1
            a = np.bincount(values[halves.a], minlength=width)
            b = np.bincount(values[halves.b], minlength=width)
            worst = int(np.abs(a - b).max())
            assert worst <= MARGINAL_IMBALANCE_SHARE * n, (
                f"{name} is out of balance by {worst} cells in a pool of {n}")


def test_an_even_stratum_splits_evenly_whichever_side_starts_it() -> None:
    """The half of the construction that is exact, as opposed to merely close."""
    n = 400
    positions = np.arange(n)
    # Two cells in every stratum: 2 guides x 4 batches x 4 depth quartiles, 50 each.
    guide = np.tile(np.repeat([0, 1], 2), n // 4)
    batch = np.tile(np.arange(4), n // 4)
    umi = np.tile(np.array([1e3, 1e4, 1e5, 1e6]), n // 4)
    halves = stratified_halves(positions, guide, batch, umi,
                               SeedPath.root(1).then(phase="t"))
    for values in (guide, batch, depth_quartiles(umi)):
        width = int(values.max()) + 1
        a = np.bincount(values[halves.a], minlength=width)
        b = np.bincount(values[halves.b], minlength=width)
        assert np.array_equal(a, b), "even strata must split exactly, not nearly"


def test_the_split_is_a_function_of_its_seed_path(small_index) -> None:
    pool = _pool(small_index, "A")
    path = SeedPath.root(9).then(phase="t", pert="A", rep=2)
    first = stratified_halves(*pool, path)
    assert np.array_equal(first.a, stratified_halves(*pool, path).a)
    assert not np.array_equal(first.a, stratified_halves(*pool, path.then(rep=3)).a)


def test_guide_halves_divide_whole_guides(small_index) -> None:
    positions, guide, _batch, _umi = _pool(small_index, "A")
    halves = guide_halves(positions, guide, SeedPath.root(1).then(phase="t"))
    assert halves is not None
    lookup = dict(zip(positions.tolist(), guide.tolist(), strict=True))
    assert {lookup[p] for p in halves.a.tolist()}.isdisjoint(
        {lookup[p] for p in halves.b.tolist()}), "a guide on both sides is not a guide split"


def test_guide_halves_are_unavailable_with_one_guide(small_index) -> None:
    """142 of the 150 real perturbations have a single guide, so this is the normal case."""
    positions, _guide, _batch, _umi = _pool(small_index, "A")
    assert guide_halves(positions, np.zeros(len(positions), dtype=np.int64),
                        SeedPath.root(1).then(phase="t")) is None


def test_subsample_rungs_are_nested(small_index) -> None:
    """A larger rung must contain every cell of a smaller one, or the ladder is not a ladder."""
    halves = stratified_halves(*_pool(small_index, small_index.control_label),
                               SeedPath.root(4).then(phase="t"))
    subsets = nested_subsets(halves, (4, 8, 16), SeedPath.root(4).then(phase="t"))
    a4, b4 = subsets[4]
    a8, b8 = subsets[8]
    a16, b16 = subsets[16]
    assert set(a4.tolist()) <= set(a8.tolist()) <= set(a16.tolist())
    assert set(b4.tolist()) <= set(b8.tolist()) <= set(b16.tolist())
    assert len(a4) == 4 and len(a16) == 16


def test_a_rung_above_what_is_available_is_left_out(small_index) -> None:
    halves = stratified_halves(*_pool(small_index, "C"), SeedPath.root(5).then(phase="t"))
    assert max(nested_subsets(halves, (2, 1000), SeedPath.root(5).then(phase="t"))) == 2


def test_ladder_levels_stop_at_what_is_available() -> None:
    assert ladder_levels(60, (25, 50, 100, 200)) == (25, 50, 60)
    assert ladder_levels(10, (25, 50)) == (10,)
