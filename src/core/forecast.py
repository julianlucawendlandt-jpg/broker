"""Layer 4: closed-form effective depth, information and power: the analytic shortcut for what
core.power measures by simulation, and the single-library ceiling 1 + beta.

Notation: N held-out reads, K folds, d extra parameters of the candidate, F the depth-weighted
mean of phi(N_u, beta), s the expected gain per read from the effect; rho = 1/(K - 1),
N_tr = N (K - 1) / K.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

import numpy as np
from scipy import sparse, stats

from . import models
from .types import Design, Forecast, ReplicatedCounts


def phi(N: float, beta: float) -> float:
    """Variance inflation of a Dirichlet-multinomial: (N + beta) / (1 + beta); 1 if beta = inf."""
    return 1.0 if math.isinf(beta) else (N + beta) / (1.0 + beta)


def n_eff(N: float, beta: float) -> float:
    """Effective depth N / phi = N (1 + beta) / (N + beta); N if beta = inf."""
    return N if math.isinf(beta) else N / phi(N, beta)


def required_depth(target: float, beta: float) -> float:
    """The N with n_eff(N, beta) = target; inf if target >= 1 + beta."""
    if math.isinf(beta):
        return float(target)
    if target >= 1.0 + beta:
        return math.inf
    return target * beta / (1.0 + beta - target)


def _schur(info: np.ndarray, n_z: int) -> np.ndarray:
    """Information of the trailing block after profiling out the leading n_z parameters."""
    hh = info[n_z:, n_z:]
    if n_z == 0:
        return hh
    zz, zh = info[:n_z, :n_z], info[:n_z, n_z:]
    return hh - zh.T @ np.linalg.pinv(zz, rcond=1e-12, hermitian=True) @ zh


def information(p: np.ndarray, h: np.ndarray, Z: np.ndarray | None, N: float) -> Any:
    """Per-unit Fisher information for the hypothesis coefficient(s) after profiling out the
    baseline columns Z: the Schur complement of N (diag p - p p') in the basis [Z, h]. A float
    for one hypothesis column."""
    p = np.asarray(p, dtype=np.float64)
    H = np.asarray(h, dtype=np.float64).reshape(len(p), -1)
    Zm = np.zeros((len(p), 0)) if Z is None else np.asarray(Z, dtype=np.float64).reshape(len(p),
                                                                                        -1)
    B = np.hstack([Zm, H])
    M = N * (np.diag(p) - np.outer(p, p))
    out = _schur(B.T @ M @ B, Zm.shape[1])
    return float(out[0, 0]) if out.shape == (1, 1) else out


def _baseline_covariates(base: Any) -> tuple[str, ...]:
    model = getattr(base, "model", None)
    return tuple(getattr(model, "covariates", ()))


def dataset_information(template: ReplicatedCounts, base: Any, hypothesis: str,
                        depths: Mapping[str, float]) -> tuple[float, float]:
    """(I_tot, ibar = I_tot / sum N): information for the hypothesis coefficient with the
    baseline columns profiled out of the information summed over units (the baseline
    coefficients are shared by all units, see docs/SPEC_CHANGES.md)."""
    ids = [u.id for u in template.units]
    probs = base.position_probs(template, ids)
    p = np.concatenate([probs[u] for u in ids])
    Z = models.design_matrix(template, ids, _baseline_covariates(base), [])
    H = models.design_matrix(template, ids, [], [hypothesis])
    X = sparse.hstack([Z.X, H.X], format="csr")
    n_u = np.array([depths[u] for u in ids], dtype=np.float64)
    info = models.fisher_information(X, p, Z.seg, np.arange(len(p)), n_u)
    i_h = _schur(info, Z.X.shape[1])
    total = float(np.trace(i_h)) if i_h.size else 0.0
    return total, total / float(n_u.sum())


def signal_from_info(delta: float, ibar: float) -> float:
    """Expected gain per read from the effect: s = delta^2 ibar / 2."""
    return 0.5 * delta * delta * ibar


def gain_distribution(s: float, F: float, d: int, N: float,
                      K: int) -> tuple[float, float, float, float]:
    """(mu, sd, mu0, sd0) of the held-out gain per read: mu = s - F d / (2 N_tr);
    var = 2 F s / N + K F^2 d rho (1 + rho / 2) / N^2; mu0, sd0 the same with s = 0."""
    rho = 1.0 / (K - 1)
    n_tr = N * (K - 1) / K

    def moments(signal: float) -> tuple[float, float]:
        mu = signal - F * d / (2.0 * n_tr)
        var = 2.0 * F * signal / N + K * F * F * d * rho * (1.0 + rho / 2.0) / (N * N)
        return mu, math.sqrt(var)

    mu, sd = moments(s)
    mu0, sd0 = moments(0.0)
    return mu, sd, mu0, sd0


def power_from(dist: tuple[float, float, float, float], alpha: float) -> tuple[float, float]:
    """(c, power): c = mu0 + z_{1-alpha} sd0; power = 1 - Phi((c - mu) / sd)."""
    mu, sd, mu0, sd0 = dist
    c = mu0 + float(stats.norm.ppf(1.0 - alpha)) * sd0
    return c, float(stats.norm.sf((c - mu) / sd))


def design_depths(template: ReplicatedCounts, design: Design) -> dict[str, float]:
    """Expected reads per unit and library: the fixed N, or m x the template's mean total."""
    if design.N is not None:
        return {u.id: float(design.N) for u in template.units}
    reps = template.independent
    return {u.id: design.m * float(np.mean([template.counts[(r, "main")][k].sum()
                                             for r in reps]))
            for k, u in enumerate(template.units)}


def forecast(template: ReplicatedCounts, base: Any, hypothesis: str, delta: float, beta: float,
             design: Design, metric: str, alpha: float) -> Forecast:
    """Forecast {power, s, F, n_eff_max = 1 + beta, status}; NOT_APPLICABLE (power None) if the
    metric is not a log-likelihood. K is the number of groups (the default number of folds)."""
    ceiling = 1.0 + beta
    if metric != "loglik":
        return Forecast(power=None, s=None, F=None, n_eff_max=ceiling, status="NOT_APPLICABLE")
    depths = design_depths(template, design)
    _, ibar = dataset_information(template, base, hypothesis, depths)
    s = signal_from_info(delta, ibar)
    n = np.array(list(depths.values()))
    F = float(np.sum(n * np.array([phi(x, beta) for x in n])) / n.sum())
    d = template.feature(hypothesis).n_columns
    K = len({u.group for u in template.units})
    _, pw = power_from(gain_distribution(s, F, d, float(n.sum()), K), alpha)
    return Forecast(power=pw, s=s, F=F, n_eff_max=ceiling, status="OK")
