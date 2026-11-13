"""Layer 3: permutation p-value for the held-out gain, shuffling the hypothesis within strata."""
from __future__ import annotations

from typing import Any

import numpy as np

from . import rng, transfer
from .models import FitCache
from .types import BinMap, Feature, FoldAssignment, NullResult, ReplicatedCounts


class PermutationGroups(tuple):
    """Per unit (dataset order), the position-index groups that share a stratum value.

    Carries the unit ids so permutations are keyed by unit, not by list order (AC-07)."""

    unit_ids: tuple

    def __new__(cls, groups: list, unit_ids: tuple) -> PermutationGroups:
        out = super().__new__(cls, groups)
        out.unit_ids = unit_ids
        return out


def permutation_groups(ds: ReplicatedCounts, stratum: str | None) -> PermutationGroups:
    """Per unit, the groups of positions sharing a stratum value (sorted by value); one group
    of all positions if stratum is None."""
    out = []
    for k, u in enumerate(ds.units):
        if stratum is None:
            out.append((np.arange(u.length),))
        else:
            s = ds.strata[stratum][k]
            out.append(tuple(np.flatnonzero(s == v) for v in np.unique(s)))
    return PermutationGroups(out, tuple(u.id for u in ds.units))


def permute_feature(feature: Feature, groups: PermutationGroups, seed: int, j: int) -> Feature:
    """A Feature with values shuffled within every group of every unit; generator
    derive(seed, "perm", j, unit)."""
    ids = getattr(groups, "unit_ids", None) or tuple(range(len(groups)))
    values = []
    for k, (v, unit_groups) in enumerate(zip(feature.values, groups, strict=True)):
        gen = rng.derive(seed, "perm", j, ids[k])
        out = np.array(v, copy=True)
        for g in unit_groups:
            out[g] = v[g][gen.permutation(len(g))]
        values.append(out)
    return Feature(kind=feature.kind, values=tuple(values), levels=feature.levels, k=feature.k)


def p_value(g_obs: float, g_null: np.ndarray) -> float:
    """(1 + #{g_null >= g_obs}) / (1 + n)."""
    g_null = np.asarray(g_null, dtype=np.float64)
    return float((1 + np.sum(g_null >= g_obs)) / (1 + len(g_null)))


def run(ds: ReplicatedCounts, h: str, base: Any, cand: Any, cache: FitCache,
        assignment: FoldAssignment, bin_map: BinMap, min_total: int, stratum: str | None,
        n_perm: int, seed: int) -> NullResult:
    """g_obs and every g_null are the headline cross-pair g_rw of transfer.run (n_boot = 0).
    Permutation j scores cand.with_overrides({h: permuted feature}); the baseline comes from the
    shared cache, so it is never refitted."""
    def g(candidate: Any) -> float:
        return transfer.run(ds, h, base, candidate, cache, assignment, bin_map, min_total, 0,
                            seed).g_rw

    g_obs = g(cand)
    groups = permutation_groups(ds, stratum)
    feature = ds.feature(h)
    g_null = tuple(g(cand.with_overrides({h: permute_feature(feature, groups, seed, j)}))
                   for j in range(n_perm))
    return NullResult(g_obs=g_obs, g_null=g_null, p=p_value(g_obs, np.array(g_null)),
                      stratum=stratum)
