"""Design matrices: features encoded as sparse columns, memoised by feature identity, and the
row pattern of non-zero pairs that the information is assembled from."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property

import numpy as np
from scipy import sparse

from ...types import Feature, FrozenMap, MissingFeature, ReplicatedCounts
from .layout import _IdentityLRU

_DESIGNS = _IdentityLRU(256)


@dataclass(frozen=True, eq=False)
class DesignMatrix:
    X: sparse.csr_matrix
    seg: np.ndarray
    pos: np.ndarray
    blocks: Mapping        # feature name -> column slice
    columns: tuple         # column names

    @cached_property
    def pattern(self) -> _RowPattern:
        return _RowPattern(self.X)


def _lookup(ds: ReplicatedCounts, name: str, overrides: Mapping | None,
            covariate: bool) -> Feature:
    if overrides and name in overrides:
        return overrides[name]
    first, second = (ds.covariates, ds.hypotheses) if covariate else (ds.hypotheses,
                                                                      ds.covariates)
    if name in first:
        return first[name]
    if name in second:
        return second[name]
    raise MissingFeature(f"feature {name!r} is not in the dataset")


def design_matrix(ds: ReplicatedCounts, unit_ids: Sequence[str], covariates: Sequence[str],
                  hypotheses: Sequence[str], overrides: Mapping | None = None) -> DesignMatrix:
    """One row per position of the selected units (unit order). Categorical: one column per level
    (-1 gives none); multi-categorical: one column per level, the number of times the level
    occurs in the row; binary: one column; continuous(k): k columns. `overrides` (name -> Feature,
    values in dataset unit order) replace the dataset's features.

    Cached by the identity of the features and units: a simulated dataset shares both with its
    template, so its design matrices are built once."""
    names = [(c, True) for c in covariates] + [(h, False) for h in hypotheses]
    features = tuple(_lookup(ds, n, overrides, cov) for n, cov in names)
    idx = tuple(ds.unit_index[u] for u in unit_ids)
    key = (tuple(names), tuple(id(f) for f in features), id(ds.units), idx)
    return _DESIGNS.get(key, lambda: _design_matrix(ds, idx, names, features),
                        keep=(features, ds.units))


def release_designs(features: Sequence[Feature]) -> None:
    """Drop the cached design matrices built from any of `features`, for features no later call
    uses (one permutation's). A design keeps its pair pattern, whose size grows with the square
    of the non-zeros per row, so such entries would otherwise fill memory (SC-33)."""
    ids = {id(f) for f in features}
    _DESIGNS.discard(lambda key: not ids.isdisjoint(key[1]))


def _design_matrix(ds: ReplicatedCounts, idx: tuple, names: list,
                   features: tuple) -> DesignMatrix:
    lengths = np.array([ds.units[k].length for k in idx], dtype=np.int64)
    n_rows = int(lengths.sum())
    seg = np.repeat(np.arange(len(idx)), lengths)
    pos = np.concatenate([np.arange(n) for n in lengths]) if len(idx) else np.zeros(0, np.int64)
    rows, cols, vals, blocks, columns = [], [], [], {}, []
    start = 0
    for (name, _), f in zip(names, features, strict=True):
        if len(f.values) != len(ds.units):
            raise MissingFeature(f"feature {name!r} does not cover the dataset's units")
        values = [f.values[k] for k in idx]
        if any(v.shape[0] != n for v, n in zip(values, lengths, strict=True)):
            raise MissingFeature(f"feature {name!r} does not match the units' lengths")
        v = np.concatenate(values) if values else np.zeros(0)
        width = f.n_columns
        r = np.arange(n_rows)
        if f.kind == "CATEGORICAL":
            keep = v >= 0
            rows.append(r[keep]); cols.append(start + v[keep]); vals.append(np.ones(keep.sum()))  # noqa: E702,E501
            columns += [f"{name}[{level}]" for level in range(width)]
        elif f.kind == "MULTI_CATEGORICAL":
            multi = v.reshape(n_rows, -1) if n_rows else np.zeros((0, 1), np.int64)
            rr, cc = np.nonzero(multi >= 0)
            rows.append(rr); cols.append(start + multi[rr, cc]); vals.append(np.ones(len(rr)))  # noqa: E702,E501
            columns += [f"{name}[{level}]" for level in range(width)]
        elif f.kind == "BINARY":
            keep = v != 0
            rows.append(r[keep]); cols.append(np.full(keep.sum(), start)); vals.append(v[keep].astype(float))  # noqa: E702,E501
            columns.append(name)
        else:
            dense = v.reshape(n_rows, width)
            rr, cc = np.nonzero(dense)
            rows.append(rr); cols.append(start + cc); vals.append(dense[rr, cc])  # noqa: E702
            columns += [f"{name}[{j}]" for j in range(width)] if width > 1 else [name]
        blocks[name] = slice(start, start + width)
        start += width
    if rows:
        X = sparse.csr_matrix((np.concatenate(vals), (np.concatenate(rows),
                                                      np.concatenate(cols))),
                              shape=(n_rows, start))
        X.sum_duplicates()          # a level repeated within a MULTI_CATEGORICAL row adds up
    else:
        X = sparse.csr_matrix((n_rows, 0))
    return DesignMatrix(X=X, seg=seg, pos=pos, blocks=FrozenMap(blocks), columns=tuple(columns))


PAIR_LIMIT = 20_000_000   # above this many same-row pairs of non-zeros, Gram via sparse products


class _RowPattern:
    """Non-zeros of a fixed sparse X and all pairs of non-zeros sharing a row, so that
    sum_i w_i x_i x_i' and per-group sums of w_i x_i become single bincounts.

    The pairs grow with the square of the non-zeros per row (a MULTI_CATEGORICAL feature puts m
    in every row). Above PAIR_LIMIT pairs they are not built and `weighted_gram` uses the sparse
    product X' diag(w) X instead: the same matrix, memory linear in the non-zeros."""

    def __init__(self, X: sparse.csr_matrix):
        X = sparse.csr_matrix(X)
        X.sort_indices()
        self.X = X
        self.K = X.shape[1]
        per_row = np.diff(X.indptr)
        self.row = np.repeat(np.arange(X.shape[0]), per_row)
        self.col, self.val = X.indices.astype(np.int64), X.data.astype(np.float64)
        self.sparse_gram = int(np.sum(per_row.astype(np.int64) ** 2)) > PAIR_LIMIT
        if self.sparse_gram:
            return
        a_parts, b_parts = [], []
        for m in np.unique(per_row[per_row > 0]):
            starts = X.indptr[:-1][per_row == m]
            idx = starts[:, None] + np.arange(m)[None, :]
            a_parts.append(np.repeat(idx, m, axis=1).ravel())
            b_parts.append(np.tile(idx, (1, m)).ravel())
        a = np.concatenate(a_parts) if a_parts else np.zeros(0, np.int64)
        b = np.concatenate(b_parts) if b_parts else np.zeros(0, np.int64)
        self.pair_row = self.row[a]
        self.pair_flat = self.col[a] * self.K + self.col[b]
        self.pair_val = self.val[a] * self.val[b]

    def weighted_gram(self, w_row: np.ndarray) -> np.ndarray:
        """sum_i w_i x_i x_i'."""
        if self.sparse_gram:
            weighted = sparse.csr_matrix(self.X.multiply(np.asarray(w_row)[:, None]))
            return np.asarray((self.X.T @ weighted).toarray(), dtype=np.float64)
        return np.bincount(self.pair_flat, weights=w_row[self.pair_row] * self.pair_val,
                           minlength=self.K * self.K).reshape(self.K, self.K)

    def flat_index(self, group_of_row: np.ndarray) -> np.ndarray:
        """Cell of every non-zero in a (group, column) table; reusable across calls."""
        return group_of_row[self.row] * self.K + self.col

    def group_sums(self, weights_row: np.ndarray, flat: np.ndarray,
                   n_groups: int) -> np.ndarray:
        """Per group: sum_{i in group} weight_i x_i, shape (n_groups, K)."""
        return np.bincount(flat, weights=weights_row[self.row] * self.val,
                           minlength=n_groups * self.K).reshape(n_groups, self.K)
