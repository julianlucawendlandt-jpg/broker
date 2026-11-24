"""Layer 1: the numerical kernels: per-case aggregation, cells, case folds, a batched penalised
logistic fit on cell aggregates, case bootstraps, the intraclass correlation and Holm's
adjustment.

Every model the core fits is additive in binary slice indicators, so its likelihood depends on
the data only through success and run counts per *cell* (a combination of indicator values).
Fits therefore run on a handful of cells, batched over permutations or simulations.
"""
from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np
from scipy.special import expit, log_expit

from core import numerics, rng

INTERCEPT_SD = 10.0     # prior sd of the intercept (log odds); slopes use EvalSpec.prior_sd
MAX_STEP = 5.0          # largest Newton step (log odds), guards the first iterations


def per_case(case: np.ndarray, success: np.ndarray, n_cases: int) -> tuple[np.ndarray, np.ndarray]:
    """(successes, runs) per case."""
    k = np.bincount(case, weights=success.astype(np.float64), minlength=n_cases)
    n = np.bincount(case, minlength=n_cases).astype(np.float64)
    return k, n


def cells(columns: Sequence[np.ndarray], n_cases: int) -> tuple[np.ndarray, np.ndarray]:
    """(cell per case, design): every combination of the binary columns is a cell, coded
    sum 2^j * column_j; design is (2^m, 1 + m): an intercept and the column values of each
    cell."""
    m = len(columns)
    code = np.zeros(n_cases, dtype=np.int64)
    for j, col in enumerate(columns):
        code += np.asarray(col, dtype=np.int64) << j
    design = np.ones((2 ** m, 1 + m))
    for c in range(2 ** m):
        for j in range(m):
            design[c, 1 + j] = (c >> j) & 1
    return code, design


def aggregate(cell: np.ndarray, values: np.ndarray, n_cells: int,
              mask: np.ndarray | None = None) -> np.ndarray:
    """Sum of `values` per cell, batched: cell is (n,) or (P, n), values (n,) or (P, n);
    returns (P, n_cells). Cases where `mask` is False are left out."""
    cell = np.atleast_2d(cell)
    values = np.atleast_2d(np.asarray(values, dtype=np.float64))
    p = max(cell.shape[0], values.shape[0])
    cell = np.broadcast_to(cell, (p, cell.shape[1]))
    values = np.broadcast_to(values, (p, values.shape[1]))
    if mask is not None:
        values = values * mask
    out = np.empty((p, n_cells))
    for c in range(n_cells):
        out[:, c] = np.where(cell == c, values, 0.0).sum(axis=1)
    return out


def fit(design: np.ndarray, k: np.ndarray, n: np.ndarray, prior_sd: float,
        max_iter: int = 100, tol: float = 1e-9) -> np.ndarray:
    """Penalised logistic regression on cell aggregates, batched over P fits.

    design (C, d); k, n (P, C) successes and runs per cell. Gaussian priors: sd INTERCEPT_SD on
    the intercept, prior_sd on the slopes (they keep empty cells and perfect separation
    finite). Returns the posterior modes, (P, d)."""
    k, n = np.atleast_2d(k), np.atleast_2d(n)
    d = design.shape[1]
    precision = np.full(d, 1.0 / prior_sd ** 2)
    precision[0] = 1.0 / INTERCEPT_SD ** 2
    rate = np.clip((k.sum(1) + 0.5) / (n.sum(1) + 1.0), 1e-6, 1 - 1e-6)
    b = np.zeros((k.shape[0], d))
    b[:, 0] = np.log(rate / (1 - rate))
    for _ in range(max_iter):
        p = expit(b @ design.T)
        grad = (k - n * p) @ design - b * precision
        w = n * p * (1 - p)
        hess = np.einsum("pc,cd,ce->pde", w, design, design) + np.diag(precision)
        step = np.linalg.solve(hess, grad[..., None])[..., 0]
        big = np.abs(step).max(axis=1, keepdims=True)
        step = np.where(big > MAX_STEP, step * (MAX_STEP / np.maximum(big, 1e-300)), step)
        b = b + step
        if np.abs(step).max() < tol:
            break
    return b


def loglik(design: np.ndarray, b: np.ndarray, k: np.ndarray, n: np.ndarray) -> np.ndarray:
    """Binomial log likelihood (without the binomial coefficient) per cell, (P, C)."""
    eta = b @ design.T
    return k * log_expit(eta) + (n - k) * log_expit(-eta)


def folds(n_cases: int, eligible: np.ndarray, n_folds: int, seed: int,
          key: str) -> np.ndarray:
    """A fold per case (-1 for cases not eligible): eligible cases in a seeded random order,
    dealt round-robin into n_folds folds."""
    out = np.full(n_cases, -1, dtype=np.int64)
    idx = np.flatnonzero(eligible)
    order = rng.derive(seed, "folds", key).permutation(len(idx))
    out[idx[order]] = np.arange(len(idx)) % n_folds
    return out


def case_means(k: np.ndarray, n: np.ndarray) -> np.ndarray:
    return k / np.where(n > 0, n, 1.0)


def bootstrap_mean(values: np.ndarray, n_boot: int, seed: int, key: str) -> tuple[float, float]:
    """95 % percentile interval of the mean of `values` (one per case), resampling cases;
    degenerate at the mean if n_boot = 0."""
    values = np.asarray(values, dtype=np.float64)
    if len(values) == 0:
        return (math.nan, math.nan)
    if n_boot == 0:
        m = float(values.mean())
        return (m, m)
    draws = rng.derive(seed, "bootstrap", key).integers(0, len(values), size=(n_boot,
                                                                              len(values)))
    return numerics.percentile_interval(values[draws].mean(axis=1))


def bootstrap_ratio(num: np.ndarray, den: np.ndarray, n_boot: int, seed: int,
                    key: str) -> tuple[float, float]:
    """95 % percentile interval of sum(num) / sum(den), resampling cases."""
    num, den = np.asarray(num, dtype=np.float64), np.asarray(den, dtype=np.float64)
    if len(num) == 0 or den.sum() <= 0:
        return (math.nan, math.nan)
    if n_boot == 0:
        r = float(num.sum() / den.sum())
        return (r, r)
    draws = rng.derive(seed, "bootstrap", key).integers(0, len(num), size=(n_boot, len(num)))
    weights = np.stack([np.bincount(d, minlength=len(num)) for d in draws]).astype(np.float64)
    with np.errstate(invalid="ignore", divide="ignore"):
        return numerics.percentile_interval((weights @ num) / (weights @ den))


def bootstrap_diff(inside: np.ndarray, outside: np.ndarray, n_boot: int, seed: int,
                   key: str) -> tuple[float, float]:
    """95 % interval of mean(inside) - mean(outside), resampling the cases of each group."""
    if len(inside) == 0 or len(outside) == 0:
        return (math.nan, math.nan)
    if n_boot == 0:
        d = float(np.mean(inside) - np.mean(outside))
        return (d, d)
    g = rng.derive(seed, "bootstrap", key)
    a = np.asarray(inside)[g.integers(0, len(inside), size=(n_boot, len(inside)))].mean(1)
    b = np.asarray(outside)[g.integers(0, len(outside), size=(n_boot, len(outside)))].mean(1)
    return numerics.percentile_interval(a - b)


def icc(k: np.ndarray, n: np.ndarray) -> float | None:
    """ANOVA intraclass correlation of binary outcomes grouped by case (cases with n > 0); None
    when no case has two runs or every outcome is the same. Clipped to [0, 1]."""
    keep = n > 0
    k, n = k[keep], n[keep]
    total, groups = n.sum(), len(n)
    if groups < 2 or total <= groups:
        return None
    mean = k.sum() / total
    y = k / n
    msb = float((n * (y - mean) ** 2).sum() / (groups - 1))
    msw = float((n * y * (1 - y)).sum() / (total - groups))
    n0 = float((total - (n ** 2).sum() / total) / (groups - 1))
    den = msb + (n0 - 1) * msw
    if den <= 0:
        return None
    return float(min(1.0, max(0.0, (msb - msw) / den)))


def flaky_share(k: np.ndarray, n: np.ndarray) -> float | None:
    """Among cases run at least twice, the share with mixed outcomes."""
    twice = n >= 2
    if not twice.any():
        return None
    mixed = (k[twice] > 0) & (k[twice] < n[twice])
    return float(mixed.mean())


def holm(p: Sequence[float]) -> list[float]:
    """Holm step-down adjusted p values (NaN stays NaN and does not count as a test)."""
    p = np.asarray(p, dtype=np.float64)
    out = np.full(len(p), np.nan)
    idx = np.flatnonzero(~np.isnan(p))
    m = len(idx)
    order = idx[np.argsort(p[idx], kind="stable")]
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (m - rank) * p[i]))
        out[i] = running
    return out.tolist()


def n_tests(p: Sequence[float]) -> int:
    return int(np.sum(~np.isnan(np.asarray(p, dtype=np.float64))))


def perm_p(null: np.ndarray, observed: np.ndarray) -> np.ndarray:
    """(1 + #null >= observed) / (1 + len(null)) for each observed value."""
    s = np.sort(np.asarray(null, dtype=np.float64))
    above = len(s) - np.searchsorted(s, np.asarray(observed, dtype=np.float64), side="left")
    return (1.0 + above) / (1.0 + len(s))


def beta_params(mean: np.ndarray, rho: float | None) -> tuple[np.ndarray, np.ndarray] | None:
    """(a, b) of the beta distribution with this mean and intraclass correlation rho
    (rho = 1 / (a + b + 1)); None when rho is None or 0 (no case-to-case variation)."""
    if rho is None or rho <= 1e-6:
        return None
    rho = min(rho, 1 - 1e-6)
    s = 1.0 / rho - 1.0
    mean = np.clip(mean, 1e-6, 1 - 1e-6)
    return mean * s, (1 - mean) * s


def binomial_crn(p: np.ndarray, n: np.ndarray, uniforms: np.ndarray) -> np.ndarray:
    """Successes per case from common random numbers: uniforms (P, cases, max_runs), the first
    n[c] of case c compared with p (P, cases)."""
    j = np.arange(uniforms.shape[2])
    use = j[None, None, :] < n[None, :, None]
    return ((uniforms < p[..., None]) & use).sum(axis=2).astype(np.float64)
