"""Stratified permutation nulls: is a block about biology, or about the experiment's bookkeeping?

Each block is tested against its own permutation null, not against zero. The block's values are
permuted across perturbations (Level A) or across pairs (Level B) **within strata** matched on
quantile bins of basal expression, cell count and median depth. That destroys the block's
identity while preserving the technical properties it correlates with.

The distinction this draws is the whole point. A block of gene annotations will predict the
signed effect partly because the annotated genes are the highly expressed ones, and highly
expressed genes are measured more precisely. Permuting the block freely would leave that
advantage intact in the observed value and remove it from the null, and the block would look
informative. Permuting within strata matched on expression leaves the advantage in *both*, so
only what the block says beyond "this gene is well measured" survives.

A block counts as carrying signal only when its observed held-out improvement exceeds the 95th
percentile of its own stratified null. A block that does not survive permutation was never
about biology — it was reading the experiment's bookkeeping.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
from core.nulls import p_value
from core.power import threshold

from vcclib.seeds import SeedPath
from vcclib.stats import decile_bins, matched_strata

#: Permutations per block. The spec's minimum.
DEFAULT_PERMUTATIONS = 1000

#: The most quantile bins per matching variable. The number actually used is chosen from the
#: number of rows, because this is a cap and not a target.
MATCH_BINS = 10

#: The fewest rows a stratum should hold on average. A permutation can only move a row that
#: shares its stratum with another, so strata finer than this leave the null with no power: the
#: permuted value is nearly the observed one and the block passes or fails by luck. At Level A
#: there are only about 145 rows, and crossing three variables at ten bins each asks for up to a
#: thousand strata — the first Level A run came out with a leverage of 0.15, meaning six rows in
#: seven could not be permuted at all.
MIN_STRATUM_OCCUPANCY = 4


@dataclass(frozen=True)
class Strata:
    """The strata a block's values are permuted within."""

    index: np.ndarray
    n_strata: int
    variables: tuple[str, ...]
    movable: int
    n_bins: int = 0

    @property
    def leverage(self) -> float:
        """The share of rows that sit in a stratum with more than one member.

        A permutation can only move a row that shares its stratum with another. If this is
        low, the null is nearly the observed value and the test has no power — which is a fact
        about the stratification, not about the block, and must be reported as such.
        """
        return self.movable / len(self.index) if len(self.index) else math.nan

    def as_dict(self) -> dict[str, object]:
        return {"variables": list(self.variables), "n_strata": self.n_strata,
                "n_bins_per_variable": self.n_bins, "movable_rows": self.movable,
                "leverage": self.leverage}


def bins_for(n_rows: int, n_variables: int, cap: int = MATCH_BINS,
             occupancy: int = MIN_STRATUM_OCCUPANCY) -> int:
    """How many quantile bins per variable `n_rows` can support when crossing `n_variables`.

    Crossing v variables at b bins makes up to b**v strata, so the bin count that leaves about
    `occupancy` rows per stratum is the v-th root of `n_rows / occupancy`. Capped at `cap` and
    floored at 2, since one bin is no stratification at all.

    This is the difference between a null with power and a null without: at Level A it picks 3
    bins rather than 10, which is 27 strata over 145 rows instead of a thousand.
    """
    if n_rows <= 0 or n_variables <= 0:
        return 2
    target = max(n_rows / max(occupancy, 1), 1.0)
    return int(max(2, min(cap, int(target ** (1.0 / n_variables)))))


def build_strata(variables: dict[str, Sequence[float]], n_bins: int = 0) -> Strata:
    """Cross the quantile bins of each matching variable into one stratum index per row.

    `n_bins` of 0 — the default — chooses the bin count from the number of rows with
    `bins_for`, so the strata are as fine as the data can support and no finer. Pass a number
    to override it.
    """
    names = tuple(sorted(variables))
    if not names:
        raise ValueError("a stratified null needs at least one matching variable")
    n_rows = len(np.asarray(variables[names[0]]))
    bins = int(n_bins) if n_bins else bins_for(n_rows, len(names))
    index, n_strata = matched_strata(*[decile_bins(variables[name], bins) for name in names])
    sizes = np.bincount(index, minlength=n_strata)
    return Strata(index=index, n_strata=n_strata, variables=names,
                  movable=int(np.sum(sizes[index] > 1)), n_bins=bins)


def permute_within(values: np.ndarray, strata: Strata, seed_path: SeedPath) -> np.ndarray:
    """One permutation of `values`, shuffling rows only within their own stratum.

    A block with several columns is permuted by **one** row permutation applied to all of them,
    so the block keeps its joint values and the test is of the block rather than of its columns
    taken apart. This is the same rule the framework applies to the components of a bundle in
    `core.nulls.permute_features`.
    """
    values = np.asarray(values, dtype=np.float64)
    order = np.arange(values.shape[0])
    generator = seed_path.generator()
    for stratum in range(strata.n_strata):
        members = np.flatnonzero(strata.index == stratum)
        if len(members) > 1:
            order[members] = members[generator.permutation(len(members))]
    return values[order]


@dataclass(frozen=True)
class NullResult:
    """One block's observed improvement against its own stratified null."""

    block: str
    observed: float
    null_median: float
    null_p95: float
    p_value: float
    n_permutations: int
    leverage: float

    @property
    def carries_signal(self) -> bool:
        return (math.isfinite(self.observed) and math.isfinite(self.null_p95)
                and self.observed > self.null_p95)

    def as_row(self) -> dict[str, object]:
        return {"block": self.block, "observed_delta_ll": self.observed,
                "null_median": self.null_median, "null_p95": self.null_p95,
                "p_value": self.p_value, "n_permutations": self.n_permutations,
                "stratum_leverage": self.leverage,
                "carries_signal": self.carries_signal}


def test_block(block: str, observed: float, permuted_value: Callable[[int], float],
               strata: Strata, n_permutations: int = DEFAULT_PERMUTATIONS) -> NullResult:
    """Compare a block's observed improvement with its stratified permutation null.

    `permuted_value(j)` must refit and re-score the model with permutation `j` of this block's
    values and return the held-out improvement; everything else about the model stays as it is,
    so the only difference between the observed value and a null draw is the block's identity.
    """
    draws = np.array([permuted_value(j) for j in range(int(n_permutations))],
                     dtype=np.float64)
    finite = draws[np.isfinite(draws)]
    if len(finite) == 0:
        return NullResult(block, observed, math.nan, math.nan, math.nan, 0, strata.leverage)
    return NullResult(block=block, observed=observed,
                      null_median=float(np.median(finite)),
                      null_p95=float(threshold(finite, alpha=0.05)),
                      p_value=float(p_value(observed, finite)),
                      n_permutations=len(finite), leverage=strata.leverage)
