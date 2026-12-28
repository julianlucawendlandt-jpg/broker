"""Layer 2: the stratified split-half protocol and the nested subsample ladder.

One half of a perturbation's cells acts as a prediction, the other as truth; their agreement
bounds what any model can reach, because no model has access to information the experiment did
not capture.

Three decisions in here are the ones that decide whether the resulting number is a measurement
ceiling or an artefact, and each is implemented deliberately:

* **The split is stratified**, on the cross of guide, batch and within-perturbation depth
  quartile. An unstratified split measures guide heterogeneity and batch effects rather than
  sampling noise, and understates the ceiling.
* **The halves are the same size**, within and across strata. Alternation inside a stratum
  balances it; the side that starts each stratum alternates with the running balance, so the
  leftovers of odd strata cancel instead of accumulating. At most one cell is discarded.
* **The controls are split too**, by the same function, so the A side can be referenced
  against one control half and the B side against the other. Subtracting the same control mean
  on both sides correlates the two delta vectors through shared control noise and inflates the
  ceiling; this is the single easiest way to get a wrong answer in Phase 1.

The ladder is nested: level `m` takes the first `m` cells of one fixed random order per side,
so a larger level is a superset of a smaller one and the measured curve is monotone in
sampling terms by construction rather than by luck.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from .seeds import SeedPath
from .stats import matched_strata

#: Quantile bins of depth used in the stratification, within the pool being split.
DEPTH_BINS = 4


@dataclass(frozen=True)
class Halves:
    """A disjoint, equal-sized split of one pool of cells, with how it was reached."""

    a: np.ndarray
    b: np.ndarray
    discarded: int
    n_strata: int
    scheme: str

    @property
    def size(self) -> int:
        """Cells per side."""
        return len(self.a)

    def check_disjoint(self) -> None:
        """Assert the halves share no cell. Cheap, and the failure it catches is silent."""
        if np.intersect1d(self.a, self.b).size:
            raise AssertionError("the halves of a split share a cell")

    def as_dict(self) -> dict[str, object]:
        return {"split_scheme": self.scheme, "split_size": self.size,
                "split_discarded": self.discarded, "split_strata": self.n_strata}


def depth_quartiles(total_umi: np.ndarray, n_bins: int = DEPTH_BINS) -> np.ndarray:
    """The depth bin of each cell, computed within the pool that is being split.

    Within-pool rather than global: the stratification exists to make the two halves of *this*
    perturbation comparable, and a perturbation whose cells are all deep would otherwise land
    in one global bin and gain no stratification at all.
    """
    values = np.asarray(total_umi, dtype=np.float64)
    if len(values) == 0:
        return np.zeros(0, dtype=np.int64)
    edges = np.quantile(values, np.linspace(0.0, 1.0, int(n_bins) + 1)[1:-1])
    return np.searchsorted(np.unique(edges), values, side="right").astype(np.int64)


def stratified_halves(positions: Sequence[int], guide_codes: np.ndarray,
                      batch_codes: np.ndarray, total_umi: np.ndarray,
                      seed_path: SeedPath) -> Halves:
    """Split `positions` into equal, disjoint halves, stratified on guide x batch x depth.

    `guide_codes`, `batch_codes` and `total_umi` are the values of the cells at `positions`,
    in the same order. Returns the positions themselves, not indices into them.

    Within a stratum the cells are shuffled and dealt alternately, so an even stratum splits
    evenly however it is dealt. An odd stratum gives its leftover cell to whichever side it
    starts with, and that choice is made in two tiers. The running total comes first, because
    letting it drift past one cell is what forces cells to be discarded. When the total is
    already even either side may take the leftover, and that free choice goes to whichever of
    the stratum's guide, batch and depth levels is furthest out of balance.

    The second tier is what the stratification is actually for. With strata this fine most hold
    one or two cells, and alternating blindly keeps only the totals even while letting each
    variable's own balance drift with the random order the strata happen to be visited in.
    """
    positions = np.asarray(positions, dtype=np.int64)
    if len(positions) < 2:
        return Halves(a=positions[:0], b=positions[:0], discarded=len(positions), n_strata=0,
                      scheme="cells")
    strata, n_strata = matched_strata(np.asarray(guide_codes, dtype=np.int64),
                                      np.asarray(batch_codes, dtype=np.int64),
                                      depth_quartiles(total_umi))
    variables = (np.asarray(guide_codes, dtype=np.int64),
                 np.asarray(batch_codes, dtype=np.int64), depth_quartiles(total_umi))
    generator = seed_path.generator()
    a_parts: list[np.ndarray] = []
    b_parts: list[np.ndarray] = []
    # One running imbalance per level of each stratification variable, plus the total. A
    # stratum of odd size hands one cell to whichever side starts it, so which side that is
    # has to be chosen rather than alternated: the strata are visited in random order, and a
    # single counter keeps the totals even while leaving each variable's own balance to
    # chance. With strata this fine most of them hold one or two cells, which is exactly when
    # that matters: it is the guide and batch balance the stratification exists to protect.
    imbalance = [np.zeros(int(v.max()) + 1, dtype=np.int64) for v in variables]
    total = 0
    for stratum in generator.permutation(n_strata):
        selected = strata == stratum
        members = positions[selected]
        if len(members) == 0:
            continue
        shuffled = members[generator.permutation(len(members))]
        levels = [int(v[selected][0]) for v in variables]
        if len(shuffled) % 2 == 0:
            first = 0  # an even stratum splits evenly whichever side starts it
        elif total != 0:
            # The total comes first: letting it drift past one costs discarded cells.
            first = 0 if total < 0 else 1
        else:
            # The total is even, so either side may take the leftover cell. Spend that free
            # choice on the variable that is furthest out of balance.
            pressure = sum(int(c[level]) for c, level in zip(imbalance, levels, strict=True))
            first = 0 if pressure <= 0 else 1
        second = 1 - first
        a_parts.append(shuffled[first::2])
        b_parts.append(shuffled[second::2])
        shift = len(shuffled[first::2]) - len(shuffled[second::2])
        total += shift
        for counter, level in zip(imbalance, levels, strict=True):
            counter[level] += shift
    a = np.sort(np.concatenate(a_parts)) if a_parts else positions[:0]
    b = np.sort(np.concatenate(b_parts)) if b_parts else positions[:0]
    a, b, discarded = _equalise(a, b, generator)
    halves = Halves(a=a, b=b, discarded=discarded, n_strata=int(n_strata), scheme="cells")
    halves.check_disjoint()
    return halves


def guide_halves(positions: Sequence[int], guide_codes: np.ndarray,
                 seed_path: SeedPath) -> Halves | None:
    """Split `positions` by dividing whole guides between the halves, or None if impossible.

    The gap between this and `stratified_halves` estimates how much of a perturbation's noise
    comes from reagent heterogeneity rather than from sampling. It needs at least two guides;
    with one guide there is nothing to divide and None is returned, which the caller records
    rather than silently treating as zero.
    """
    positions = np.asarray(positions, dtype=np.int64)
    codes = np.asarray(guide_codes, dtype=np.int64)
    levels = np.unique(codes)
    if len(levels) < 2 or len(positions) < 2:
        return None
    generator = seed_path.generator()
    order = levels[generator.permutation(len(levels))]
    a_guides: list[int] = []
    b_guides: list[int] = []
    a_size = b_size = 0
    for guide in order:
        size = int(np.sum(codes == guide))
        if a_size <= b_size:
            a_guides.append(int(guide))
            a_size += size
        else:
            b_guides.append(int(guide))
            b_size += size
    if not a_guides or not b_guides:
        return None
    a = np.sort(positions[np.isin(codes, a_guides)])
    b = np.sort(positions[np.isin(codes, b_guides)])
    a, b, discarded = _equalise(a, b, generator)
    if len(a) == 0:
        return None
    halves = Halves(a=a, b=b, discarded=discarded, n_strata=len(levels), scheme="guides")
    halves.check_disjoint()
    return halves


def _equalise(a: np.ndarray, b: np.ndarray,
              generator: np.random.Generator) -> tuple[np.ndarray, np.ndarray, int]:
    """Trim the larger side at random until the halves are equal; how many cells were dropped.

    With the stratum alternation above this drops at most one cell for a cell split. A guide
    split can be far from balanced — guides are not the same size — and there the trimming is
    the price of comparing two equally deep halves.
    """
    target = min(len(a), len(b))
    discarded = len(a) + len(b) - 2 * target
    if len(a) > target:
        a = np.sort(a[generator.permutation(len(a))[:target]])
    if len(b) > target:
        b = np.sort(b[generator.permutation(len(b))[:target]])
    return a, b, int(discarded)


def ladder_levels(available: int, requested: Sequence[int]) -> tuple[int, ...]:
    """The ladder levels for a side of `available` cells: those at or below it, plus itself.

    Truncating at the available cells is what the spec means by "truncated at the
    perturbation's available cells"; the top rung is always the full half, so the half-size
    value the correction starts from is always measured.
    """
    if available <= 0:
        return ()
    levels = sorted({int(m) for m in requested if 0 < int(m) < available} | {int(available)})
    return tuple(levels)


def nested_subsets(halves: Halves, levels: Sequence[int],
                   seed_path: SeedPath) -> dict[int, tuple[np.ndarray, np.ndarray]]:
    """For each level `m`, the first `m` cells of one fixed random order per side.

    One order per side per replicate, so the subsets of different levels are nested and a
    larger ladder rung always contains a smaller one.
    """
    generator = seed_path.generator()
    a_order = halves.a[generator.permutation(len(halves.a))]
    b_order = halves.b[generator.permutation(len(halves.b))]
    return {int(m): (np.sort(a_order[:int(m)]), np.sort(b_order[:int(m)]))
            for m in levels if int(m) <= halves.size}
