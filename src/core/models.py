"""Layer 2: position-profile models. Fit on a View, score held-out counts, cache fits.

A model gives each unit a probability distribution over its positions; unit totals are
conditioned on, so abundance never enters. Log-likelihoods omit the multinomial coefficient and
are computed on the bins of the view's BinMap.
"""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Any

import numpy as np
import scipy.linalg
from scipy import sparse

from . import binning, numerics
from .types import (Feature, FitDidNotConverge, FrozenMap, MissingFeature, ReplicatedCounts,
                    View)

# --- Identity-keyed memo ----------------------------------------------------------------------


class _IdentityLRU:
    """A small LRU keyed by object identities. The keyed objects are kept alive with the entry,
    so an id in a key can never be reused while the entry exists."""

    def __init__(self, size: int):
        self.size, self._d = size, OrderedDict()

    def get(self, key: tuple, make: Callable[[], Any], keep: tuple = ()) -> Any:
        hit = self._d.get(key)
        if hit is not None:
            self._d.move_to_end(key)
            return hit[1]
        value = make()
        self._d[key] = (keep, value)
        if len(self._d) > self.size:
            self._d.popitem(last=False)
        return value


_LAYOUTS = _IdentityLRU(256)
_DESIGNS = _IdentityLRU(256)


# --- Layout of a set of units: rows (positions) and bins --------------------------------------


@dataclass(frozen=True, eq=False)
class Layout:
    """Rows are the positions of the selected units in unit order; bins are numbered globally
    and increase along the rows, so units and bins are contiguous runs of rows."""
    seg: np.ndarray        # unit index per row
    pos: np.ndarray        # position per row
    bins: np.ndarray       # global bin index per row
    bin_unit: np.ndarray   # unit index per bin
    n_units: int
    n_bins: int
    starts: np.ndarray     # first row of every unit
    bin_starts: np.ndarray  # first row of every bin
    ds_rows: np.ndarray    # row index into the dataset's concatenated positions

    @property
    def identity_bins(self) -> bool:
        """True when every row is its own bin (bin width 1)."""
        return self.n_bins == len(self.seg)


def layout(ds: ReplicatedCounts, unit_ids: Sequence[str], bin_map: Any) -> Layout:
    """Rows and bins of the units (cached by the identity of the units and the BinMap)."""
    ids = tuple(unit_ids)
    return _LAYOUTS.get((id(ds.units), ids, id(bin_map)), lambda: _layout(ds, ids, bin_map),
                        keep=(ds.units, bin_map))


def _first_rows(labels: np.ndarray) -> np.ndarray:
    """Index of the first row of every run of equal labels."""
    if len(labels) == 0:
        return np.zeros(0, np.int64)
    return np.flatnonzero(np.concatenate([[True], labels[1:] != labels[:-1]]))


def _layout(ds: ReplicatedCounts, unit_ids: Sequence[str], bin_map: Any) -> Layout:
    idx = np.array([ds.unit_index[u] for u in unit_ids], dtype=np.int64)
    lengths = np.array([ds.units[k].length for k in idx], dtype=np.int64)
    seg = np.repeat(np.arange(len(unit_ids)), lengths)
    starts = _first_rows(seg)
    pos = np.arange(len(seg)) - starts[seg] if len(seg) else np.zeros(0, np.int64)
    ds_rows = ds.row_offsets[idx][seg] + pos if len(seg) else np.zeros(0, np.int64)
    if bin_map is None or getattr(bin_map, "w", 1) == 1 and all(
            len(bin_map.widths[u]) == n for u, n in zip(unit_ids, lengths, strict=True)):
        bins, bin_unit = np.arange(len(seg)), seg
    else:
        counts = np.array([len(bin_map.widths[u]) for u in unit_ids], dtype=np.int64)
        offsets = np.concatenate([[0], np.cumsum(counts)[:-1]]) if len(counts) else counts
        bins = np.concatenate([bin_map.bin_of[u] + o
                               for u, o in zip(unit_ids, offsets, strict=True)]) \
            if len(idx) else np.zeros(0, np.int64)
        bin_unit = np.repeat(np.arange(len(unit_ids)), counts)
    bins = np.asarray(bins, dtype=np.int64)
    return Layout(seg=seg, pos=pos, bins=bins, bin_unit=np.asarray(bin_unit, dtype=np.int64),
                  n_units=len(unit_ids), n_bins=int(len(bin_unit)), starts=starts,
                  bin_starts=_first_rows(bins), ds_rows=ds_rows)


def view_layout(view: View) -> tuple[Layout, np.ndarray]:
    """The layout of a view and its position counts per row."""
    lay = layout(view.dataset, view.unit_ids, view.bin_map)
    return lay, view.row_counts(lay.ds_rows).astype(np.float64)


# --- Design matrices ---------------------------------------------------------------------------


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


# --- Likelihood pieces -------------------------------------------------------------------------


def conditional_logp(X: Any, beta: np.ndarray, seg: np.ndarray, n_units: int) -> np.ndarray:
    """log q per row: eta - segment_logsumexp(eta), eta = X beta."""
    eta = np.asarray(X @ np.asarray(beta, dtype=np.float64), dtype=np.float64).ravel() \
        if X.shape[1] else np.zeros(X.shape[0])
    return eta - numerics.segment_logsumexp(eta, seg, n_units)[seg]


def loglik_binned(logq: np.ndarray, y: np.ndarray, seg: np.ndarray, bin_of: np.ndarray,
                  n_bins: int) -> tuple[np.ndarray, np.ndarray]:
    """Per unit (ll, n): ll = sum_b y_b log q_b over bins with y_b > 0; n = unit total.

    `bin_of` is the global bin index of every row."""
    n_units = int(seg.max()) + 1 if len(seg) else 0
    yb = np.bincount(bin_of, weights=y, minlength=n_bins)
    lqb = binning.bin_logprobs(logq, bin_of, n_bins)
    bin_unit = np.zeros(n_bins, dtype=np.int64)
    bin_unit[bin_of] = seg
    contrib = np.where(yb > 0, yb * np.where(yb > 0, lqb, 0.0), 0.0)
    return (np.bincount(bin_unit, weights=contrib, minlength=n_units),
            np.bincount(seg, weights=y, minlength=n_units))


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


def _information(pat: _RowPattern, p: np.ndarray, n_u: np.ndarray, seg: np.ndarray,
                 seg_flat: np.ndarray, binned: tuple | None) -> np.ndarray:
    """I = sum_b (N_u / q_b) a_b a_b' - sum_u N_u xbar_u xbar_u' (see fisher_information).
    `binned` is None at bin width 1, else (bin_flat, n_bins, q_b, N_u of every bin)."""
    if binned is None:
        A = pat.weighted_gram(n_u[seg] * p)
    else:
        bin_flat, n_bins, qb, n_bin = binned
        a = pat.group_sums(p, bin_flat, n_bins)
        w = np.divide(n_bin, qb, out=np.zeros(n_bins), where=qb > 0)
        A = a.T @ (w[:, None] * a)
    xbar = pat.group_sums(p, seg_flat, len(n_u))
    return A - xbar.T @ (n_u[:, None] * xbar)


def fisher_information(X: Any, p: np.ndarray, seg: np.ndarray, bin_of: np.ndarray,
                       n_per_unit: np.ndarray) -> np.ndarray:
    """K x K expected information of the binned conditional multinomial.

    I = sum_b (N_u / q_b) a_b a_b' - sum_u N_u xbar_u xbar_u', with a_b = sum_{i in b} p_i x_i,
    q_b = sum_{i in b} p_i and xbar_u = sum_{i in u} p_i x_i. `bin_of` is the global bin of
    every row.
    """
    pat = _RowPattern(X)
    if pat.K == 0:
        return np.zeros((0, 0))
    p = np.asarray(p, dtype=np.float64)
    n_u = np.asarray(n_per_unit, dtype=np.float64)
    seg, bin_of = np.asarray(seg), np.asarray(bin_of)
    n_bins = int(bin_of.max()) + 1 if len(p) else 0
    binned = None
    if not (n_bins == len(p) and np.array_equal(bin_of, np.arange(len(p)))):
        bin_unit = np.zeros(n_bins, dtype=np.int64)
        bin_unit[bin_of] = seg
        binned = (pat.flat_index(bin_of), n_bins,
                  np.bincount(bin_of, weights=p, minlength=n_bins), n_u[bin_unit])
    return _information(pat, p, n_u, seg, pat.flat_index(seg), binned)


class _Terms:
    """Everything fixed during one fit (rows, bins, counts, structure of X), so that an
    evaluation is a few vectorised passes: (LL, dLL/dbeta, information) at row logits eta."""

    def __init__(self, lay: Layout, y: np.ndarray, pattern: _RowPattern):
        self.lay, self.y, self.pat = lay, y, pattern
        self.n_u = np.add.reduceat(y, lay.starts) if len(y) else np.zeros(0)
        self.n_row = self.n_u[lay.seg]
        self.seg_flat = pattern.flat_index(lay.seg)
        self.pos_y = y > 0
        if not lay.identity_bins:
            self.yb = np.add.reduceat(y, lay.bin_starts)
            self.pos_yb = self.yb > 0
            self.bin_flat = pattern.flat_index(lay.bins)
            self.n_bin = self.n_u[lay.bin_unit]

    def __call__(self, eta: np.ndarray, X: Any) -> tuple[float, np.ndarray, np.ndarray]:
        lay = self.lay
        logp = eta - numerics.contiguous_logsumexp(eta, lay.starts, lay.seg)[lay.seg]
        p = np.exp(logp)
        if lay.identity_bins:
            ll = float(self.y[self.pos_y] @ logp[self.pos_y])
            resid = self.y - self.n_row * p
            binned = None
        else:
            lqb = numerics.contiguous_logsumexp(logp, lay.bin_starts, lay.bins)
            ll = float(self.yb[self.pos_yb] @ lqb[self.pos_yb])
            qb = np.exp(lqb)
            ratio = np.divide(self.yb, qb, out=np.zeros_like(self.yb), where=qb > 0)
            resid = p * (ratio[lay.bins] - self.n_row)
            binned = (self.bin_flat, lay.n_bins, qb, self.n_bin)
        grad = np.asarray(X.T @ resid).ravel()
        if self.pat.K == 0:
            return ll, grad, np.zeros((0, 0))
        return ll, grad, _information(self.pat, p, self.n_u, lay.seg, self.seg_flat, binned)


def _layout_from_bins(seg: np.ndarray, bin_of: np.ndarray) -> Layout:
    """A Layout for rows given only their unit and global bin (both contiguous)."""
    n_units = int(seg.max()) + 1 if len(seg) else 0
    n_bins = int(bin_of.max()) + 1 if len(bin_of) else 0
    bin_unit = np.zeros(n_bins, dtype=np.int64)
    bin_unit[bin_of] = seg
    return Layout(seg=seg, pos=np.zeros_like(seg), bins=bin_of, bin_unit=bin_unit,
                  n_units=n_units, n_bins=n_bins, starts=_first_rows(seg),
                  bin_starts=_first_rows(bin_of), ds_rows=np.zeros_like(seg))


def penalized_objective(beta: np.ndarray, X: Any, seg: np.ndarray, y: np.ndarray,
                        bin_of: np.ndarray, prior_sd: float) -> tuple[float, np.ndarray,
                                                                      np.ndarray]:
    """(value, gradient, information) with value = -LL/N + beta'beta / (2 prior_sd^2 N)."""
    return _glm_objective(X, _layout_from_bins(np.asarray(seg), np.asarray(bin_of)),
                          np.asarray(y, dtype=np.float64), prior_sd)(beta)


def _glm_objective(X: Any, lay: Layout, y: np.ndarray, prior_sd: float,
                   pattern: _RowPattern | None = None) -> Callable[[np.ndarray], tuple]:
    N = float(y.sum())
    if N <= 0:
        raise ValueError("no reads in the fitting set")
    lam = 1.0 / prior_sd ** 2
    X = sparse.csr_matrix(X)
    terms = _Terms(lay, y, pattern or _RowPattern(X))
    ridge = lam * np.eye(X.shape[1])

    def objective(beta: np.ndarray) -> tuple[float, np.ndarray, np.ndarray]:
        eta = np.asarray(X @ beta).ravel() if X.shape[1] else np.zeros(X.shape[0])
        ll, g, info = terms(eta, X)
        value = (-ll + 0.5 * lam * float(beta @ beta)) / N
        return value, (-g + lam * beta) / N, (info + ridge) / N

    return objective


def _solve(info: np.ndarray, grad: np.ndarray) -> np.ndarray:
    try:
        return scipy.linalg.cho_solve(scipy.linalg.cho_factor(info), grad)
    except (np.linalg.LinAlgError, ValueError):
        return np.linalg.lstsq(info, grad, rcond=None)[0]


LINE_SEARCH_SLACK = 1e-9    # a failed line search counts as converged below this predicted decrease


def newton_solve(objective: Callable[[np.ndarray], tuple], beta0: np.ndarray,
                 tol: float = 1e-12, max_iter: int = 100) -> tuple[np.ndarray, dict]:
    """Minimise objective(beta) -> (value, gradient, information) by Newton steps with the
    information as curvature, halving the step until the value decreases. Converged when the
    decrease of a step is below `tol`: either the predicted decrease -g'step/2 of the Newton
    step (the step is then taken without another evaluation) or the realised decrease of an
    accepted step (that step is kept).

    Not converged (info["converged"] False, with info["reason"]): a non-finite value or
    gradient, a Newton step that is not a descent direction, max_iter reached, or no step length down to 1e-10 decreasing the value while
    the predicted decrease is still >= LINE_SEARCH_SLACK (below it the failure is rounding at
    the optimum and counts as converged)."""
    beta = np.array(beta0, dtype=np.float64)
    value, grad, info = objective(beta)
    converged, reason, it = len(beta) == 0, None, 0
    while not converged and it < max_iter:
        if not (np.isfinite(value) and np.all(np.isfinite(grad))):
            reason = "non-finite objective"
            break
        it += 1
        step = -_solve(info, grad)
        predicted = -0.5 * float(grad @ step)
        if predicted < -tol:
            reason = "not a descent direction (information not positive definite)"
            break
        if predicted < tol:
            beta = beta + step
            converged = True
            break
        t, trial = 1.0, None
        while t >= 1e-10:
            trial = objective(beta + t * step)
            if trial[0] <= value:
                break
            t *= 0.5
        else:
            converged = predicted < LINE_SEARCH_SLACK
            reason = None if converged else "line search failed"
            break
        decrease = value - trial[0]
        beta = beta + t * step
        value, grad, info = trial
        converged = decrease < tol
    if not converged and reason is None:
        reason = "max_iter reached"
    return beta, {"iterations": it, "converged": bool(converged), "value": float(value),
                  "reason": reason}


def _require_converged(model: Any, info: dict) -> None:
    if not info["converged"]:
        raise FitDidNotConverge(f"{type(model).__name__} fit: {info['reason']} after "
                                f"{info['iterations']} iterations")


# --- Models and fits ---------------------------------------------------------------------------


class FittedModel:
    """Common scoring path: subclasses give log q per row for a set of units."""

    def row_logq(self, ds: ReplicatedCounts, unit_ids: Sequence[str]) -> np.ndarray:
        raise NotImplementedError

    def position_probs(self, ds: ReplicatedCounts, unit_ids: Sequence[str]) -> dict:
        """q per unit (positive, sums to 1); MissingFeature if a needed feature is absent."""
        logq = self.row_logq(ds, unit_ids)
        lengths = [ds.units[ds.unit_index[u]].length for u in unit_ids]
        parts = np.split(np.exp(logq), np.cumsum(lengths)[:-1]) if lengths else []
        return dict(zip(unit_ids, parts, strict=True))

    def logprob(self, view: View) -> tuple[dict, dict]:
        """(ll[u], n[u]) of the view's counts (binned by its BinMap)."""
        memo = self.__dict__.setdefault("_logprob_memo", {})
        hit = memo.get(view.key)
        if hit is not None and hit[0] is view.dataset:     # the id in the key is still valid
            return hit[1]
        lay, y = view_layout(view)
        logq = self.row_logq(view.dataset, view.unit_ids)
        ll, n = loglik_binned(logq, y, lay.seg, lay.bins, lay.n_bins)
        out = (dict(zip(view.unit_ids, ll.tolist(), strict=True)),
               dict(zip(view.unit_ids, [int(round(v)) for v in n], strict=True)))
        memo[view.key] = (view.dataset, out)
        return out


class Fixed:
    """A fixed profile q, the same for every unit (no fitting)."""

    def __init__(self, q: Sequence[float]):
        self.q = np.asarray(q, dtype=np.float64)
        self.key = ("Fixed", tuple(self.q.tolist()))

    def fit(self, view: View) -> FixedFit:
        return FixedFit(self)


class FixedFit(FittedModel):
    def __init__(self, model: Fixed):
        self.model = model

    def row_logq(self, ds: ReplicatedCounts, unit_ids: Sequence[str]) -> np.ndarray:
        out = []
        for u in unit_ids:
            if ds.units[ds.unit_index[u]].length != len(self.model.q):
                raise ValueError(f"unit {u} does not have the fixed profile's length")
            out.append(np.log(self.model.q))
        return np.concatenate(out) if out else np.zeros(0)

    @property
    def params(self) -> tuple[np.ndarray, np.ndarray]:
        return np.zeros(0), np.zeros((0, 0))


class GLM:
    """Conditional multinomial GLM: log q = X beta - log-normaliser, Gaussian prior N(0, sd^2)."""

    def __init__(self, covariates: Sequence[str], hypotheses: Sequence[str],
                 prior_sd: float = 1.0, overrides: Mapping | None = None):
        self.covariates = tuple(covariates)
        self.hypotheses = tuple(hypotheses)
        self.prior_sd = float(prior_sd)
        self.overrides = FrozenMap(overrides or {})
        self.key = ("GLM", self.covariates, self.hypotheses, self.prior_sd,
                    tuple(sorted((n, f.digest) for n, f in self.overrides.items())))

    def with_overrides(self, overrides: Mapping) -> GLM:
        return GLM(self.covariates, self.hypotheses, self.prior_sd,
                   {**self.overrides, **overrides})

    def design(self, ds: ReplicatedCounts, unit_ids: Sequence[str]) -> DesignMatrix:
        return design_matrix(ds, unit_ids, self.covariates, self.hypotheses, self.overrides)

    def initial_beta(self, dm: DesignMatrix, y: np.ndarray, ds: ReplicatedCounts) -> np.ndarray:
        """Start of the Newton iterations: centred log pooled frequencies on every categorical
        covariate block (the exact optimum of a per-position baseline), zero elsewhere. Only
        the number of iterations depends on it, not the optimum."""
        beta = np.zeros(dm.X.shape[1])
        for name in self.covariates:
            f = _lookup(ds, name, self.overrides, True)
            if f.kind == "CATEGORICAL":
                block = dm.blocks[name]
                counts = np.asarray(dm.X[:, block].T @ y).ravel()
                cover = np.asarray(dm.X[:, block].sum(axis=0)).ravel()
                logf = np.log((counts + 0.5) / np.maximum(cover, 1.0))
                beta[block] = logf - logf.mean()
        return beta

    def fit(self, view: View) -> GLMFit:
        dm = self.design(view.dataset, view.unit_ids)
        lay, y = view_layout(view)
        objective = _glm_objective(dm.X, lay, y, self.prior_sd, dm.pattern)
        beta, info = newton_solve(objective, self.initial_beta(dm, y, view.dataset))
        _require_converged(self, info)
        return GLMFit(self, beta, info, view, dm.blocks)


class GLMFit(FittedModel):
    def __init__(self, model: GLM, beta: np.ndarray, info: dict, view: View, blocks: Mapping):
        self.model, self.beta, self.info, self.view, self.blocks = model, beta, info, view, blocks

    def row_logq(self, ds: ReplicatedCounts, unit_ids: Sequence[str]) -> np.ndarray:
        dm = self.model.design(ds, unit_ids)
        return conditional_logp(dm.X, self.beta, dm.seg, len(unit_ids))

    @property
    def params(self) -> tuple[np.ndarray, np.ndarray]:
        """(estimates, covariance = inverse of information + I / prior_sd^2) at the fit."""
        dm = self.model.design(self.view.dataset, self.view.unit_ids)
        lay, y = view_layout(self.view)
        eta = np.asarray(dm.X @ self.beta).ravel()
        _, _, info = _Terms(lay, y, dm.pattern)(eta, dm.X)
        precision = info + np.eye(len(self.beta)) / self.model.prior_sd ** 2
        return self.beta.copy(), np.linalg.inv(precision)


class Mechanistic:
    """A mechanistic model: fn(theta) gives the occupancy logits of a unit (every unit of the
    view must have that length). Gaussian prior N(theta0, prior_sd^2)."""

    def __init__(self, fn: Callable[[np.ndarray], np.ndarray], theta0: Sequence[float],
                 prior_sd: float = 1.0, jac: Callable[[np.ndarray], np.ndarray] | None = None):
        self.fn, self.jac = fn, jac
        self.theta0 = np.asarray(theta0, dtype=np.float64)
        self.prior_sd = float(prior_sd)
        self.key = ("Mechanistic", f"{fn.__module__}.{fn.__qualname__}", id(fn),
                    tuple(self.theta0.tolist()), self.prior_sd)

    def logits(self, theta: np.ndarray) -> np.ndarray:
        return np.atleast_1d(np.asarray(self.fn(theta), dtype=np.float64))

    def logit_jacobian(self, theta: np.ndarray) -> np.ndarray:
        if self.jac is not None:
            return np.asarray(self.jac(theta), dtype=np.float64)
        return numerics.jacobian(self.logits, theta)

    def _objective(self, view: View) -> Callable[[np.ndarray], tuple]:
        lay, y = view_layout(view)
        N = float(y.sum())
        if N <= 0:
            raise ValueError("no reads in the fitting set")
        lam = 1.0 / self.prior_sd ** 2

        def objective(theta: np.ndarray) -> tuple[float, np.ndarray, np.ndarray]:
            eta = self.logits(theta)[lay.pos]
            X = sparse.csr_matrix(self.logit_jacobian(theta)[lay.pos])
            ll, g, info = _Terms(lay, y, _RowPattern(X))(eta, X)
            d = theta - self.theta0
            return ((-ll + 0.5 * lam * float(d @ d)) / N, (-g + lam * d) / N,
                    (info + lam * np.eye(len(theta))) / N)

        return objective

    def fit(self, view: View) -> MechanisticFit:
        theta, info = newton_solve(self._objective(view), self.theta0.copy())
        _require_converged(self, info)
        return MechanisticFit(self, theta, info, view)


class MechanisticFit(FittedModel):
    def __init__(self, model: Mechanistic, theta: np.ndarray, info: dict, view: View):
        self.model, self.theta, self.info, self.view = model, theta, info, view

    def row_logq(self, ds: ReplicatedCounts, unit_ids: Sequence[str]) -> np.ndarray:
        logits = self.model.logits(self.theta)
        logq = logits - numerics.segment_logsumexp(logits, np.zeros(len(logits), int), 1)[0]
        for u in unit_ids:
            if ds.units[ds.unit_index[u]].length != len(logq):
                raise ValueError(f"unit {u} does not have the model's length")
        return np.tile(logq, len(unit_ids))

    @property
    def params(self) -> tuple[np.ndarray, np.ndarray]:
        _, _, info = self.model._objective(self.view)(self.theta)
        n = float(view_layout(self.view)[1].sum())
        return self.theta.copy(), np.linalg.inv(info * n)


def model_key(model: Any) -> tuple:
    return model.key


class FitCache:
    """Fits keyed by (model key, dataset, replicate, unit ids, bin width, channel)."""

    def __init__(self) -> None:
        self._fits: dict[tuple, FittedModel] = {}
        self._datasets: dict[int, ReplicatedCounts] = {}   # keeps ids in keys valid
        self.hits = 0
        self.misses = 0

    def get_or_fit(self, model: Any, view: View) -> FittedModel:
        key = (model_key(model), view.key)
        if key in self._fits:
            self.hits += 1
            return self._fits[key]
        self.misses += 1
        self._datasets[id(view.dataset)] = view.dataset
        fitted = model.fit(view)
        self._fits[key] = fitted
        return fitted
