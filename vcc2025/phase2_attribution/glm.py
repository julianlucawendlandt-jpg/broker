"""Held-out log likelihood of a feature block set, with a likelihood suited to the outcome.

The attribution metric is held-out log-likelihood improvement, which needs three things to be
right: the likelihood must suit the outcome, the fit must be penalised (hundreds of correlated
annotations over a few hundred perturbations are otherwise unidentifiable), and the held-out
value must be a *likelihood*, not a score — a Gaussian fit whose variance is estimated on the
training fold and then used on the test fold, so a model that predicts the mean well but the
spread badly is not rewarded.

Three families, as the spec sets them:

* **Gaussian** for the variance-stabilised signed effect; the variance is a parameter estimated
  on the training fold.
* **Bernoulli** for the differential-expression indicator.
* **Negative binomial** when working directly on counts, with the dispersion estimated on the
  training fold by moments and held fixed while the coefficients are fitted.

Every fit goes through the framework's `core.models.utils.optimization.newton_solve` — the same
Newton-with-line-search the framework's own GLM uses — so the convergence behaviour, and the
decision about what counts as converged, are the framework's and not a second opinion.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
from core.models.utils.optimization import newton_solve

#: Prior standard deviation on the slopes. The intercept is left unpenalised: shrinking it
#: towards zero would shrink the outcome's mean, which no feature block should be credited or
#: blamed for.
DEFAULT_PRIOR_SD = 1.0

#: Families this module fits.
FAMILIES = ("gaussian", "bernoulli", "negative_binomial")


@dataclass(frozen=True)
class Fit:
    """A fitted model and what it needs to score held-out rows."""

    family: str
    coefficients: np.ndarray
    scale: float
    converged: bool
    iterations: int
    reason: str | None

    def predict(self, design: np.ndarray) -> np.ndarray:
        """The linear predictor of new rows."""
        return np.asarray(design, dtype=np.float64) @ self.coefficients


def design_matrix(blocks: Sequence[np.ndarray], n_rows: int) -> np.ndarray:
    """An intercept column followed by the given blocks, as one dense design.

    Level A has a few hundred rows and Level B a few million by a handful of columns, so the
    design is dense by design: it is the *outcome* vectors that are long, not the features wide.
    """
    columns = [np.ones((n_rows, 1), dtype=np.float64)]
    for block in blocks:
        array = np.asarray(block, dtype=np.float64)
        columns.append(array.reshape(n_rows, -1) if array.size else np.zeros((n_rows, 0)))
    return np.hstack(columns)


def fit(design: np.ndarray, outcome: np.ndarray, family: str,
        prior_sd: float = DEFAULT_PRIOR_SD, weights: np.ndarray | None = None) -> Fit:
    """Fit one penalised GLM on the training rows."""
    design = np.asarray(design, dtype=np.float64)
    outcome = np.asarray(outcome, dtype=np.float64)
    if family not in FAMILIES:
        raise ValueError(f"unknown family {family!r}; this module fits {FAMILIES}")
    weights = np.ones(len(outcome)) if weights is None else np.asarray(weights, np.float64)
    penalty = np.full(design.shape[1], 1.0 / prior_sd ** 2)
    penalty[0] = 0.0                                   # the intercept is not shrunk
    scale = _initial_scale(family, outcome, design.shape[1])
    objective = _objective(family, design, outcome, weights, penalty, scale)
    beta, info = newton_solve(objective, _start(family, design, outcome))
    if family == "gaussian":
        residual = outcome - design @ beta
        dof = max(len(outcome) - design.shape[1], 1)
        scale = float(np.sum(weights * residual ** 2) / dof)
    elif family == "negative_binomial":
        scale = _moment_dispersion(outcome, np.exp(np.clip(design @ beta, -30, 30)))
    return Fit(family=family, coefficients=beta, scale=float(scale),
               converged=bool(info["converged"]), iterations=int(info["iterations"]),
               reason=info.get("reason"))


def log_likelihood_rows(fit_result: Fit, design: np.ndarray, outcome: np.ndarray,
                        weights: np.ndarray | None = None) -> np.ndarray:
    """The log likelihood of each held-out row under a fit, in nats.

    Per row rather than totalled, because the cluster bootstrap over perturbations resamples
    rows and needs each row's own contribution. Vectorised over rows: a loop here would be one
    GLM evaluation per row, and Level B has hundreds of thousands of them.

    The scale (Gaussian variance, negative-binomial dispersion) comes from the *training* fold:
    a model is not allowed to learn how noisy the test fold is.
    """
    design = np.asarray(design, dtype=np.float64)
    outcome = np.asarray(outcome, dtype=np.float64)
    weights = np.ones(len(outcome)) if weights is None else np.asarray(weights, np.float64)
    eta = design @ fit_result.coefficients
    if fit_result.family == "gaussian":
        variance = max(fit_result.scale, 1e-12)
        return weights * (-0.5 * math.log(2 * math.pi * variance)
                          - (outcome - eta) ** 2 / (2 * variance))
    if fit_result.family == "bernoulli":
        return weights * (outcome * _log_sigmoid(eta) + (1 - outcome) * _log_sigmoid(-eta))
    from scipy.special import gammaln
    mean = np.exp(np.clip(eta, -30, 30))
    size = 1.0 / max(fit_result.scale, 1e-9)
    return weights * (gammaln(outcome + size) - gammaln(size) - gammaln(outcome + 1.0)
                      + size * np.log(size / (size + mean))
                      + outcome * np.log(mean / (size + mean)))


def log_likelihood(fit_result: Fit, design: np.ndarray, outcome: np.ndarray,
                   weights: np.ndarray | None = None) -> float:
    """The total log likelihood of held-out rows under a fit, in nats."""
    return float(np.sum(log_likelihood_rows(fit_result, design, outcome, weights)))


def heldout_log_likelihood(design: np.ndarray, outcome: np.ndarray, fold: np.ndarray,
                           family: str, prior_sd: float = DEFAULT_PRIOR_SD) -> np.ndarray:
    """Per fold, the held-out total log likelihood of a model fitted on the other folds.

    Rows with fold -1 are not eligible and take part in neither the fit nor the score.
    """
    fold = np.asarray(fold, dtype=np.int64)
    out = np.full(int(fold.max()) + 1 if len(fold) and fold.max() >= 0 else 0, np.nan)
    for k in range(len(out)):
        test = fold == k
        train = (fold >= 0) & ~test
        if not test.any() or not train.any():
            continue
        fitted = fit(design[train], outcome[train], family, prior_sd)
        out[k] = log_likelihood(fitted, design[test], outcome[test])
    return out


def _objective(family: str, design: np.ndarray, outcome: np.ndarray, weights: np.ndarray,
               penalty: np.ndarray, scale: float) -> Callable[[np.ndarray], tuple]:
    """The penalised negative log likelihood, its gradient and its information, per unit row.

    Scaled by the row count so the convergence tolerance means the same thing whether the fit
    has three hundred rows or three million.
    """
    n = max(len(outcome), 1)
    ridge = np.diag(penalty)

    def objective(beta: np.ndarray) -> tuple[float, np.ndarray, np.ndarray]:
        eta = design @ beta
        if family == "gaussian":
            residual = outcome - eta
            value = 0.5 * float(np.sum(weights * residual ** 2)) / max(scale, 1e-12)
            gradient = -(design.T @ (weights * residual)) / max(scale, 1e-12)
            information = (design.T * (weights / max(scale, 1e-12))) @ design
        elif family == "bernoulli":
            probability = _sigmoid(eta)
            value = -float(np.sum(weights * (outcome * _log_sigmoid(eta)
                                             + (1 - outcome) * _log_sigmoid(-eta))))
            gradient = -(design.T @ (weights * (outcome - probability)))
            information = (design.T * (weights * probability * (1 - probability))) @ design
        else:
            mean = np.exp(np.clip(eta, -30, 30))
            size = 1.0 / max(scale, 1e-9)
            value = -float(np.sum(weights * (outcome * np.log(mean / (size + mean))
                                             + size * np.log(size / (size + mean)))))
            factor = size / (size + mean)
            gradient = -(design.T @ (weights * factor * (outcome - mean)))
            information = (design.T * (weights * mean * factor)) @ design
        penalised = value + 0.5 * float(beta @ (penalty * beta))
        return (penalised / n, (gradient + penalty * beta) / n, (information + ridge) / n)

    return objective


def _start(family: str, design: np.ndarray, outcome: np.ndarray) -> np.ndarray:
    """A starting point whose intercept already matches the outcome's mean."""
    beta = np.zeros(design.shape[1])
    if family == "gaussian":
        beta[0] = float(np.mean(outcome)) if len(outcome) else 0.0
    elif family == "bernoulli":
        rate = float(np.clip(np.mean(outcome) if len(outcome) else 0.5, 1e-6, 1 - 1e-6))
        beta[0] = math.log(rate / (1 - rate))
    else:
        beta[0] = math.log(max(float(np.mean(outcome)) if len(outcome) else 1.0, 1e-6))
    return beta


def _initial_scale(family: str, outcome: np.ndarray, n_parameters: int) -> float:
    if family == "gaussian":
        dof = max(len(outcome) - n_parameters, 1)
        centred = outcome - np.mean(outcome) if len(outcome) else outcome
        return max(float(np.sum(centred ** 2) / dof), 1e-12)
    if family == "negative_binomial":
        return _moment_dispersion(outcome, np.full(len(outcome),
                                                   max(float(np.mean(outcome)), 1e-6)))
    return 1.0


def _moment_dispersion(outcome: np.ndarray, mean: np.ndarray) -> float:
    """A method-of-moments dispersion for the negative binomial: var = mu + alpha mu^2."""
    if len(outcome) < 2:
        return 1e-6
    excess = float(np.mean((outcome - mean) ** 2 - mean))
    scale = float(np.mean(mean ** 2))
    return float(np.clip(excess / scale if scale > 0 else 1e-6, 1e-6, 1e6))


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 0.5 * (1.0 + np.tanh(0.5 * np.clip(x, -500, 500)))


def _log_sigmoid(x: np.ndarray) -> np.ndarray:
    """log(1 / (1 + exp(-x))), computed without overflow at either tail."""
    x = np.clip(np.asarray(x, dtype=np.float64), -500, 500)
    return np.where(x >= 0, -np.log1p(np.exp(-x)), x - np.log1p(np.exp(x)))
