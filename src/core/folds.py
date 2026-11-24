"""Layer 1: assign groups to folds, choose eligible units, split train/test and build views.

Unit id lists returned here are sorted by unit id, so results do not depend on the order in
which a dataset lists its units (AC-07).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence

import numpy as np

from .types import BinMap, FoldAssignment, FrozenMap, ReplicatedCounts, View


def unit_totals(ds: ReplicatedCounts, replicate: str, channel: str = "main") -> dict[str, int]:
    return dict(zip((u.id for u in ds.units), ds.totals(replicate, channel).tolist(),
                    strict=True))


def group_totals(ds: ReplicatedCounts, channel: str = "main") -> dict[str, int]:
    """Total count per group over all independent replicates."""
    out: dict[str, int] = {u.group: 0 for u in ds.units}
    for r in ds.independent:
        for u, total in zip(ds.units, ds.totals(r, channel).tolist(), strict=True):
            out[u.group] += total
    return out


def greedy_partition(totals: Mapping[str, float], n_folds: int) -> tuple[list[list[str]],
                                                                          np.ndarray]:
    """Largest first into the least-loaded fold; equal totals by name, equal loads to the lowest
    fold index. Returns the folds and their loads."""
    folds: list[list[str]] = [[] for _ in range(n_folds)]
    load = np.zeros(n_folds)
    for name, total in sorted(totals.items(), key=lambda kv: (-kv[1], kv[0])):
        k = int(np.argmin(load))
        folds[k].append(name)
        load[k] += total
    return folds, load


def assign(group_totals: Mapping[str, float], n_folds: int | None = None) -> FoldAssignment:
    """FoldAssignment {group: fold}; default n_folds = number of groups."""
    n = len(group_totals) if n_folds is None else int(n_folds)
    if n < 1 or n > max(len(group_totals), 1):
        raise ValueError(f"cannot split {len(group_totals)} groups into {n} folds")
    parts, _ = greedy_partition(group_totals, n)
    return FoldAssignment(fold_of=FrozenMap({g: k for k, part in enumerate(parts) for g in part}),
                          n_folds=n)


def eligible(ds: ReplicatedCounts, min_total: int, channel: str = "main",
             replicates: Sequence[str] | None = None) -> list[str]:
    """Unit ids with total >= min_total in every independent replicate (or in every one of
    `replicates`)."""
    ok = {u.id for u in ds.units}
    for r in (ds.independent if replicates is None else replicates):
        totals = unit_totals(ds, r, channel)
        ok = {u for u in ok if totals[u] >= min_total}
    return sorted(ok)


def split(ds: ReplicatedCounts, assignment: FoldAssignment, k: int, train_replicate: str,
          min_total: int, channel: str = "main",
          test_replicate: str | None = None) -> tuple[list[str], list[str]]:
    """(train ids: group not in fold k and total in the training replicate >= min_total;
    test ids: eligible and group in fold k). With `test_replicate` (evidence from held-out
    groups, SC-47), a test unit needs min_total in that replicate only."""
    fold = {u.id: assignment.fold_of[u.group] for u in ds.units}
    totals = unit_totals(ds, train_replicate, channel)
    train = sorted(u for u, f in fold.items() if f != k and totals[u] >= min_total)
    within = None if test_replicate is None else (test_replicate,)
    test = [u for u in eligible(ds, min_total, channel, within) if fold[u] == k]
    return train, test


def make_view(ds: ReplicatedCounts, replicate: str | Sequence[str], unit_ids: Sequence[str],
              bin_map: BinMap, channel: str = "main") -> View:
    """A View of `unit_ids` in one replicate, or in several pooled (a tuple of ids)."""
    rep = replicate if isinstance(replicate, str) else tuple(replicate)
    return View(dataset=ds, replicate=rep, unit_ids=tuple(unit_ids), bin_map=bin_map,
                channel=channel)
