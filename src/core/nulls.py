"""Layer 3: permutation p-value for the held-out gain, shuffling the hypothesis.

Two nulls (AnalysisSpec.null, SC-47):

- POSITIONS (the original): the hypothesis's rows are shuffled within every unit, within
  strata. It breaks where in a unit the feature sits and keeps which units carry it.
- UNITS: whole per-unit values are shuffled between units, so it breaks which units carry the
  feature. Within groups (UNITS_WITHIN_GROUPS) when the hypothesis differs between the units of
  at least one group: the comparison is then among units of the same group, so a feature that
  only marks some groups (a property of the group, not of the unit) cannot pass. When the
  hypothesis is constant within every group, shuffling inside a group changes nothing; whole
  groups are shuffled instead (GROUPS), which cannot separate the feature from anything else
  that differs between groups (the verdict says so, BETWEEN_GROUPS_ONLY).

The UNITS null swaps value arrays between units, so the units it swaps between have equal
lengths (the planner checks this before any task runs).
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import numpy as np

from . import models, rng, transfer
from .models import FitCache
from .types import BinMap, Feature, FoldAssignment, NullResult, ReplicatedCounts, UnitsNullResult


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


def _unit_keys(features: Sequence[Feature]) -> list[bytes]:
    """Per unit, a key equal for two units exactly when they hold the same values of every
    feature."""
    out = []
    for k in range(len(features[0].values)):
        parts = []
        for f in features:
            v = np.ascontiguousarray(f.values[k])
            parts.append(repr((v.dtype.str, v.shape)).encode() + v.tobytes())
        out.append(b"|".join(parts))
    return out


class UnitBlocks(tuple):
    """The groups of the UNITS null: per group (sorted by name), the unit indices (dataset
    order) of its units sorted by unit id; `scheme` UNITS_WITHIN_GROUPS or GROUPS and
    `informative` the number of groups whose units differ in the hypothesis."""

    scheme: str
    informative: int
    names: tuple

    def __new__(cls, blocks: list, scheme: str, informative: int,
                names: tuple) -> UnitBlocks:
        out = super().__new__(cls, blocks)
        out.scheme, out.informative, out.names = scheme, informative, names
        return out


def unit_blocks(ds: ReplicatedCounts, features: Sequence[Feature]) -> UnitBlocks:
    """The UNITS null's blocks for the hypothesis whose component values are `features`.
    Raises ValueError if units that would swap values differ in length."""
    keys = _unit_keys(features)
    members: dict[str, list[int]] = {}
    for k, u in enumerate(ds.units):
        members.setdefault(u.group, []).append(k)
    names = tuple(sorted(members))
    blocks = [np.array(sorted(members[g], key=lambda k: ds.units[k].id)) for g in names]
    informative = sum(len({keys[k] for k in b}) > 1 for b in blocks)
    scheme = "UNITS_WITHIN_GROUPS" if informative else "GROUPS"
    swapped = blocks if informative else [np.concatenate(blocks)] if blocks else []
    for b in swapped:
        if len({ds.units[k].length for k in b}) > 1:
            raise ValueError("the UNITS null swaps values between units of different lengths")
    return UnitBlocks(blocks, scheme, int(informative), names)


def permute_units(features: Sequence[Feature], blocks: UnitBlocks, seed: int,
                  j: int) -> tuple[Feature, ...]:
    """The features with whole unit values moved by ONE permutation applied to every feature
    (a bundle keeps its joint values). UNITS_WITHIN_GROUPS: within each group, generator
    derive(seed, "perm", j, group); GROUPS: every unit of a group takes the values of the first
    unit (by id) of the group it is mapped to, generator derive(seed, "perm", j, "groups")."""
    source = np.arange(len(features[0].values))
    if blocks.scheme == "UNITS_WITHIN_GROUPS":
        for name, b in zip(blocks.names, blocks, strict=True):
            source[b] = b[rng.derive(seed, "perm", j, name).permutation(len(b))]
    else:
        order = rng.derive(seed, "perm", j, "groups").permutation(len(blocks))
        for b, src in zip(blocks, order, strict=True):
            source[b] = blocks[src][0]
    return tuple(Feature(kind=f.kind, values=tuple(f.values[i] for i in source), levels=f.levels,
                         k=f.k) for f in features)


def p_value(g_obs: float, g_null: np.ndarray) -> float:
    """(1 + #{g_null >= g_obs}) / (1 + n)."""
    g_null = np.asarray(g_null, dtype=np.float64)
    return float((1 + np.sum(g_null >= g_obs)) / (1 + len(g_null)))


def run(ds: ReplicatedCounts, h: str, base: Any, cand: Any, cache: FitCache,
        assignment: FoldAssignment, bin_map: BinMap, min_total: int, stratum: str | None,
        n_perm: int, seed: int, components: Sequence[str] | None = None,
        null: str = "POSITIONS", evidence: str = "REPLICATES") -> NullResult:
    """g_obs and every g_null are the headline g_rw of transfer.run (n_boot = 0) under
    `evidence`. Permutation j scores cand.with_overrides({c: permuted c}) for every component c
    of h (default (h,)), all moved by one joint permutation (`null`: POSITIONS or UNITS); the
    baseline comes from the shared cache, so it is never refitted. A permutation's design
    matrices are released once it is scored (SC-33)."""
    def g(candidate: Any) -> float:
        return transfer.run(ds, h, base, candidate, cache, assignment, bin_map, min_total, 0,
                            seed, evidence).g_rw

    names = tuple(components) if components is not None else (h,)
    features = [ds.feature(c) for c in names]
    if null == "UNITS":
        blocks = unit_blocks(ds, features)

        def permute(j: int) -> tuple[Feature, ...]:
            return permute_units(features, blocks, seed, j)

        scheme, informative = blocks.scheme, blocks.informative
    else:
        groups = permutation_groups(ds, stratum)

        def permute(j: int) -> tuple[Feature, ...]:
            return permute_features(features, groups, seed, j)

        scheme, informative = "POSITIONS", 0

    def g_permuted(j: int) -> float:
        permuted = permute(j)
        try:
            return g(cand.with_overrides(dict(zip(names, permuted, strict=True))))
        finally:
            models.release_designs(permuted)

    g_obs = g(cand)
    g_null = tuple(g_permuted(j) for j in range(n_perm))
    p = p_value(g_obs, np.array(g_null))
    if null == "UNITS":
        return UnitsNullResult(g_obs=g_obs, g_null=g_null, p=p, stratum=stratum, scheme=scheme,
                               informative_groups=informative)
    return NullResult(g_obs=g_obs, g_null=g_null, p=p, stratum=stratum)
