"""Layer 3: permutation p-value for the held-out gain, shuffling the hypothesis within strata."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import numpy as np

from . import models, rng, transfer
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


def permute_features(features: Sequence[Feature], groups: PermutationGroups, seed: int,
                     j: int) -> tuple[Feature, ...]:
    """The features with their rows shuffled within every group of every unit, by ONE
    permutation per (j, unit) applied to every feature, so that the components of a bundle keep
    their joint values at every position; generator derive(seed, "perm", j, unit)."""
    ids = getattr(groups, "unit_ids", None) or tuple(range(len(groups)))
    per_feature: list[list[np.ndarray]] = [[] for _ in features]
    for k, unit_groups in enumerate(groups):
        gen = rng.derive(seed, "perm", j, ids[k])
        orders = [g[gen.permutation(len(g))] for g in unit_groups]
        for f, out in zip(features, per_feature, strict=True):
            v = f.values[k]
            w = np.array(v, copy=True)
            for g, order in zip(unit_groups, orders, strict=True):
                w[g] = v[order]
            out.append(w)
    return tuple(Feature(kind=f.kind, values=tuple(v), levels=f.levels, k=f.k)
                 for f, v in zip(features, per_feature, strict=True))


def permute_feature(feature: Feature, groups: PermutationGroups, seed: int, j: int) -> Feature:
    """One feature shuffled within every group of every unit (permute_features of one)."""
    return permute_features([feature], groups, seed, j)[0]


def p_value(g_obs: float, g_null: np.ndarray) -> float:
    """(1 + #{g_null >= g_obs}) / (1 + n)."""
    g_null = np.asarray(g_null, dtype=np.float64)
    return float((1 + np.sum(g_null >= g_obs)) / (1 + len(g_null)))


def run(ds: ReplicatedCounts, h: str, base: Any, cand: Any, cache: FitCache,
        assignment: FoldAssignment, bin_map: BinMap, min_total: int, stratum: str | None,
        n_perm: int, seed: int, components: Sequence[str] | None = None) -> NullResult:
    """g_obs and every g_null are the headline cross-pair g_rw of transfer.run (n_boot = 0).
    Permutation j scores cand.with_overrides({c: permuted c}) for every component c of h
    (default (h,)), all moved by one joint permutation; the baseline comes from the shared
    cache, so it is never refitted. A permutation's design matrices are released once it is
    scored (SC-33)."""
    def g(candidate: Any) -> float:
        return transfer.run(ds, h, base, candidate, cache, assignment, bin_map, min_total, 0,
                            seed).g_rw

    def g_permuted(j: int) -> float:
        permuted = permute_features(features, groups, seed, j)
        try:
            return g(cand.with_overrides(dict(zip(names, permuted, strict=True))))
        finally:
            models.release_designs(permuted)

    names = tuple(components) if components is not None else (h,)
    g_obs = g(cand)
    groups = permutation_groups(ds, stratum)
    features = [ds.feature(c) for c in names]
    g_null = tuple(g_permuted(j) for j in range(n_perm))
    return NullResult(g_obs=g_obs, g_null=g_null, p=p_value(g_obs, np.array(g_null)),
                      stratum=stratum)
