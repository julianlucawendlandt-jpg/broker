"""The identifiability pre-check: which features are distinguishable, and how many really are.

Run before any attribution. For each feature space it reports the pairwise correlation matrix,
a clustering of features at |r| >= 0.7, the condition number, and the effective rank as the
participation ratio of the correlation matrix's eigenvalues. The output is a reduced set of
**blocks** — groups of mutually redundant features — and the effective dimensionality `d_eff`.

The decision rule the spec sets is implemented here and expected to bind: if `d_eff` at Level A
falls below roughly 10, individual coefficients at Level A are not interpretable and only
block-level results may be reported. A few hundred perturbations will not resolve hundreds of
correlated annotations, and no amount of compute changes that. The point of running the check
first is that this is discovered before the attribution, not argued about after it.

The eigenvalues come from the framework's `core.identifiability.spectrum`, so this check and the
framework's own identifiability task read the same spectrum of the same kind of matrix.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from vcclib.stats import effective_rank

#: Absolute correlation at or above which two features are put in the same block.
CLUSTER_THRESHOLD = 0.7

#: Below this effective dimensionality, only block-level results may be reported.
MIN_INTERPRETABLE_DEFF = 10.0


@dataclass(frozen=True)
class Block:
    """A group of mutually redundant features, reported and tested as one thing."""

    name: str
    members: tuple[str, ...]
    columns: tuple[int, ...]

    def as_dict(self) -> dict[str, object]:
        return {"block": self.name, "n_members": len(self.members),
                "members": list(self.members)}


@dataclass(frozen=True)
class Identifiability:
    """One feature space's pre-check."""

    space: str
    features: tuple[str, ...]
    n_rows: int
    correlation: np.ndarray
    blocks: tuple[Block, ...]
    d_eff: float
    condition_number: float
    dropped: Mapping[str, str]

    @property
    def coefficients_interpretable(self) -> bool:
        """Whether individual coefficients may be reported, or only blocks."""
        return self.d_eff >= MIN_INTERPRETABLE_DEFF

    def as_dict(self) -> dict[str, object]:
        return {"space": self.space, "n_features": len(self.features), "n_rows": self.n_rows,
                "n_blocks": len(self.blocks), "d_eff": self.d_eff,
                "condition_number": self.condition_number,
                "coefficients_interpretable": self.coefficients_interpretable,
                "rule": (f"d_eff >= {MIN_INTERPRETABLE_DEFF:g} is required for individual "
                         "coefficients to be interpretable; below it only block-level results "
                         "may be reported"),
                "blocks": [b.as_dict() for b in self.blocks],
                "dropped": dict(sorted(self.dropped.items()))}

    def rows(self) -> list[dict[str, object]]:
        """One row per feature, for `identifiability.tsv`."""
        block_of = {member: b.name for b in self.blocks for member in b.members}
        return [{"space": self.space, "feature": name,
                 "block": block_of.get(name, ""), "dropped": self.dropped.get(name, ""),
                 "max_abs_correlation": _max_off_diagonal(self.correlation, i)
                 if name in block_of else math.nan,
                 "d_eff": self.d_eff, "condition_number": self.condition_number}
                for i, name in enumerate(self.features)]


def analyse(space: str, names: Sequence[str], values: np.ndarray,
            threshold: float = CLUSTER_THRESHOLD,
            prior_blocks: Mapping[str, str] | None = None) -> Identifiability:
    """The pre-check of one feature space.

    `values` is rows x features. Features with no variance are dropped — they cannot carry
    signal and would make the correlation matrix undefined — and the drop is recorded rather
    than done quietly.

    `prior_blocks` optionally names the mechanism each feature belongs to. Where it is given it
    *overrides* the correlation clustering, because the spec requires candidates to be grouped
    by mechanism rather than by source database: grouping by correlation alone would produce
    several hundred restatements of "how highly expressed is this gene" spread over whichever
    blocks they happened to correlate into.
    """
    values = np.asarray(values, dtype=np.float64)
    names = tuple(str(n) for n in names)
    dropped: dict[str, str] = {}
    keep: list[int] = []
    for i, name in enumerate(names):
        column = values[:, i]
        if not np.all(np.isfinite(column)):
            dropped[name] = "has non-finite values"
        elif np.std(column) <= 1e-12:
            dropped[name] = "has no variance in this dataset"
        else:
            keep.append(i)
    kept = np.asarray(keep, dtype=np.int64)
    if len(kept) == 0:
        return Identifiability(space=space, features=names, n_rows=values.shape[0],
                               correlation=np.zeros((0, 0)), blocks=(), d_eff=0.0,
                               condition_number=math.inf, dropped=dropped)
    correlation = np.corrcoef(values[:, kept], rowvar=False)
    correlation = np.atleast_2d(correlation)
    d_eff, condition = effective_rank(correlation)
    kept_names = [names[i] for i in kept]
    groups = (_by_mechanism(kept_names, prior_blocks) if prior_blocks
              else _by_correlation(kept_names, correlation, threshold))
    blocks = tuple(Block(name=label,
                         members=tuple(sorted(members)),
                         columns=tuple(sorted(names.index(m) for m in members)))
                   for label, members in sorted(groups.items()))
    return Identifiability(space=space, features=names, n_rows=values.shape[0],
                           correlation=correlation, blocks=blocks, d_eff=d_eff,
                           condition_number=condition, dropped=dropped)


def _by_correlation(names: Sequence[str], correlation: np.ndarray,
                    threshold: float) -> dict[str, list[str]]:
    """Single-linkage clustering of features at |r| >= threshold, by union-find.

    Single linkage because the question is redundancy: a feature that is collinear with any
    member of a block cannot be told apart from that block, whatever its correlation with the
    rest of it.
    """
    parent = list(range(len(names)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    adjacency = np.abs(correlation) >= threshold
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            if adjacency[i, j]:
                a, b = find(i), find(j)
                if a != b:
                    parent[max(a, b)] = min(a, b)
    groups: dict[int, list[str]] = {}
    for i, name in enumerate(names):
        groups.setdefault(find(i), []).append(name)
    return {min(members): members for members in groups.values()}


def _by_mechanism(names: Sequence[str], prior: Mapping[str, str]) -> dict[str, list[str]]:
    """Group features by the mechanism block they were declared to belong to."""
    groups: dict[str, list[str]] = {}
    for name in names:
        groups.setdefault(prior.get(name, name), []).append(name)
    return groups


def _max_off_diagonal(correlation: np.ndarray, i: int) -> float:
    if correlation.size == 0 or i >= correlation.shape[0]:
        return math.nan
    row = np.abs(np.asarray(correlation)[i].copy())
    row[i] = 0.0
    return float(row.max()) if len(row) > 1 else 0.0
