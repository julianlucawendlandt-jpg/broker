"""Order-independent block attribution: Shapley values of held-out log-likelihood improvement.

A single hand-chosen ordering of the blocks assigns all shared variance to whichever block
comes first, which silently decides the answer. Shared variance is the normal case here — basal
expression, dispersion and detection rate all say much the same thing about a gene — so the
decomposition has to be order-independent.

* **With 12 or fewer blocks**, every subset is evaluated and the Shapley value is exact. That
  is 4096 fits at worst, and a fit over a few hundred rows is milliseconds.
* **With more**, orderings are sampled — at least 1000 — and the Monte-Carlo standard error is
  reported alongside each value, so a reader can tell a block whose share is small from one
  whose share is merely not yet resolved.

The value of a subset is the total held-out log likelihood of a model using exactly those
blocks, over folds grouped by perturbation. The marginal contribution of a block to a subset is
the difference the block makes when added to it, and a block's Shapley value is the average of
that difference over all the orders it could have been added in.
"""
from __future__ import annotations

import itertools
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from vcclib.seeds import SeedPath

#: At or below this many blocks the decomposition is exhaustive rather than sampled.
EXHAUSTIVE_LIMIT = 12

#: Sampled orderings when the decomposition cannot be exhaustive.
DEFAULT_PERMUTATIONS = 1000

#: What a subset's value is: a frozenset of block names -> held-out total log likelihood.
ValueFunction = Callable[[frozenset[str]], float]


@dataclass(frozen=True)
class Attribution:
    """One block's share of the total held-out log-likelihood improvement."""

    block: str
    value: float
    standard_error: float
    share: float
    method: str

    def as_row(self) -> dict[str, object]:
        return {"block": self.block, "delta_ll": self.value,
                "monte_carlo_se": self.standard_error, "share": self.share,
                "method": self.method}


def exhaustive(blocks: Sequence[str], value_of: ValueFunction) -> list[Attribution]:
    """Exact Shapley values over every subset of the blocks.

    Each subset is evaluated once and memoised, so the cost is 2^k evaluations rather than
    k! orderings.
    """
    names = list(blocks)
    cache: dict[frozenset[str], float] = {}

    def value(subset: frozenset[str]) -> float:
        if subset not in cache:
            cache[subset] = value_of(subset)
        return cache[subset]

    k = len(names)
    totals = dict.fromkeys(names, 0.0)
    for size in range(k):
        weight = math.factorial(size) * math.factorial(k - size - 1) / math.factorial(k)
        for subset in itertools.combinations(list(names), size):
            base = frozenset(subset)
            for name in names:
                if name in base:
                    continue
                totals[name] += weight * (value(base | {name}) - value(base))
    return _finish(totals, dict.fromkeys(names, 0.0), value(frozenset(names)),
                   value(frozenset()), "exhaustive")


def monte_carlo(blocks: Sequence[str], value_of: ValueFunction, seed_path: SeedPath,
                n_permutations: int = DEFAULT_PERMUTATIONS) -> list[Attribution]:
    """Sampled Shapley values, with the Monte-Carlo standard error of each.

    Each sampled ordering adds the blocks one at a time and credits each with the improvement
    it brought. The standard error is that of the mean over orderings, which is what says
    whether a block's value is resolved.
    """
    names = list(blocks)
    cache: dict[frozenset[str], float] = {}

    def value(subset: frozenset[str]) -> float:
        if subset not in cache:
            cache[subset] = value_of(subset)
        return cache[subset]

    generator = seed_path.generator()
    samples: dict[str, list[float]] = {n: [] for n in names}
    for _ in range(int(n_permutations)):
        order = [names[i] for i in generator.permutation(len(names))]
        current: frozenset[str] = frozenset()
        previous = value(current)
        for name in order:
            current = current | {name}
            now = value(current)
            samples[name].append(now - previous)
            previous = now
    totals = {n: float(np.mean(v)) if v else 0.0 for n, v in samples.items()}
    errors = {n: (float(np.std(v, ddof=1) / math.sqrt(len(v))) if len(v) > 1 else math.nan)
              for n, v in samples.items()}
    return _finish(totals, errors, value(frozenset(names)), value(frozenset()),
                   f"monte_carlo({int(n_permutations)})")


def decompose(blocks: Sequence[str], value_of: ValueFunction, seed_path: SeedPath,
              n_permutations: int = DEFAULT_PERMUTATIONS,
              limit: int = EXHAUSTIVE_LIMIT) -> list[Attribution]:
    """Exhaustive below the limit, Monte-Carlo above it."""
    if len(blocks) <= limit:
        return exhaustive(blocks, value_of)
    return monte_carlo(blocks, value_of, seed_path, n_permutations)


def _finish(totals: Mapping[str, float], errors: Mapping[str, float], full: float,
            empty: float, method: str) -> list[Attribution]:
    """Attach each block's share of the total improvement and sort by value, descending.

    The share is of the *total* improvement of the full model over the intercept-only model,
    which is what the Shapley values sum to. Where that total is not positive — the features
    together predict held-out rows worse than the mean does — shares are reported as NaN rather
    than as fractions of a negative number, which would rank the blocks by how much harm they
    did and present it as attribution.
    """
    improvement = full - empty
    usable = improvement > 0 and math.isfinite(improvement)
    return sorted(
        (Attribution(block=name, value=value, standard_error=errors.get(name, math.nan),
                     share=(value / improvement if usable else math.nan), method=method)
         for name, value in totals.items()),
        key=lambda a: (-a.value, a.block))


def total_improvement(value_of: ValueFunction, blocks: Sequence[str]) -> dict[str, float]:
    """The full model's held-out improvement over the intercept-only model, in nats."""
    full = value_of(frozenset(blocks))
    empty = value_of(frozenset())
    return {"full": full, "empty": empty, "improvement": full - empty}
