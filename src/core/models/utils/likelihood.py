"""Likelihood of the binned conditional multinomial: normalised log q, per-unit
log-likelihoods, and the value, gradient and Fisher information of one fit."""
from __future__ import annotations

from typing import Any

import numpy as np

from ... import binning, numerics
from .design import _RowPattern
from .layout import Layout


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
