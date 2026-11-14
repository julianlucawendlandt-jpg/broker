"""Penalised objective of the GLM, Newton's method and the convergence check."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np
import scipy.linalg
from scipy import sparse

from ...types import FitDidNotConverge
from .design import _RowPattern
from .layout import Layout, _layout_from_bins
from .likelihood import _Terms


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
