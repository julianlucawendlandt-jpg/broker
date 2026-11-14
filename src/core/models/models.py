"""The models (Fixed, GLM, Mechanistic), their fits, and the FitCache."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

import numpy as np
from scipy import sparse

from .. import numerics
from ..types import FrozenMap, ReplicatedCounts, View
from .utils.design import DesignMatrix, _lookup, _RowPattern, design_matrix
from .utils.layout import view_layout
from .utils.likelihood import _Terms, conditional_logp, loglik_binned
from .utils.optimization import _glm_objective, _require_converged, newton_solve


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
