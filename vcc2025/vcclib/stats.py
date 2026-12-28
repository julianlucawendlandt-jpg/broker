"""Layer 1: the statistical kernels this analysis needs on top of the framework's.

What is imported from the framework rather than written again:

* `core.numerics.percentile_interval` — percentile intervals by order statistics.
* `core.power.wilson` — the binomial interval the Phase 1 and G2 gates report.
* `core.power.threshold` — the value at rank ceil((1-alpha) n) of a null, i.e. its upper
  percentile, which is exactly what "the 95th percentile of its own null" means here.
* `core.nulls.p_value` — the (1 + #{null >= observed}) / (1 + n) permutation p value.
* `core.identifiability.spectrum` — the eigenvalues the Phase 2 pre-check reports as a
  condition number and an effective rank.
* `core.models.utils.optimization.newton_solve` — used by `phase2_attribution.glm`.

What is written here, and why the framework's version does not serve:

* `benjamini_hochberg` — the framework controls multiplicity with Holm (`core.verdict.holm`,
  `evalcore.stats.holm`), which controls the family-wise error rate. This analysis tests every
  perturbation for measurability and wants the false discovery rate at q = 0.05, which Holm
  does not give. It is the counterpart of the framework's function, not a replacement.
* `cluster_bootstrap_ci` — `evalcore.stats.bootstrap_mean` resamples a flat vector of cases of
  equal weight. Level B of Phase 2 has millions of rows in a few hundred clusters of very
  unequal size, and must resample the clusters.
* `fit_saturating` / `fit_decaying` — the half-size correction's curve fits. The framework's
  `core.forecast` extrapolates in depth through a closed form of its own count model, which
  does not apply to a metric produced by an external scorer.
* `matched_strata` — the decile matching the Phase 1 null and the Phase 2 permutations need.
"""
from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np
from core.identifiability import spectrum
from core.numerics import percentile_interval
from scipy import optimize

__all__ = [
    "CurveFit",
    "benjamini_hochberg",
    "cluster_bootstrap_ci",
    "decile_bins",
    "effective_rank",
    "fit_decaying",
    "fit_saturating",
    "matched_strata",
    "percentile_interval",
    "spearman_brown",
]


def benjamini_hochberg(p_values: Sequence[float]) -> list[float]:
    """Benjamini-Hochberg adjusted p values (q values), in the order given.

    NaN stays NaN and does not count towards the number of tests, matching the framework's
    `holm`. The adjusted values are made monotone from the largest p downwards, so a q value
    is never smaller than that of a more significant test.
    """
    values = np.asarray(p_values, dtype=np.float64)
    out = np.full(len(values), np.nan)
    index = np.flatnonzero(~np.isnan(values))
    m = len(index)
    if m == 0:
        return out.tolist()
    order = index[np.argsort(values[index], kind="stable")]
    running = 1.0
    for rank in range(m - 1, -1, -1):
        running = min(running, values[order[rank]] * m / (rank + 1))
        out[order[rank]] = min(1.0, running)
    return out.tolist()


def cluster_bootstrap_ci(values: Sequence[float], cluster: Sequence[int], n_boot: int,
                         seed_path: object, level: float = 0.95) -> tuple[float, float]:
    """A percentile interval of the mean of `values`, resampling whole clusters.

    `cluster` gives each value's cluster (the perturbation, at Level B). Clusters are drawn
    with replacement; the statistic of a draw is the mean over the drawn rows, so a large
    cluster carries its weight. Row-level resampling would make every feature look
    significant, which is the error this function exists to prevent.

    `seed_path` is a `seeds.SeedPath`; its generator draws the resample.
    """
    values = np.asarray(values, dtype=np.float64)
    cluster = np.asarray(cluster)
    if len(values) == 0:
        return (math.nan, math.nan)
    if n_boot == 0:
        mean = float(np.mean(values))
        return (mean, mean)
    names, inverse = np.unique(cluster, return_inverse=True)
    order = np.argsort(inverse, kind="stable")
    sizes = np.bincount(inverse, minlength=len(names))
    starts = np.concatenate([[0], np.cumsum(sizes)[:-1]])
    sums = np.add.reduceat(values[order], starts) if len(values) else np.zeros(len(names))
    sums = np.where(sizes > 0, sums, 0.0)
    draws = seed_path.generator().integers(0, len(names), size=(int(n_boot), len(names)))
    totals = sums[draws].sum(axis=1)
    counts = sizes[draws].sum(axis=1)
    means = np.divide(totals, counts, out=np.full(len(totals), np.nan), where=counts > 0)
    return percentile_interval(means, level=level)


def decile_bins(values: Sequence[float], n_bins: int = 10) -> np.ndarray:
    """The quantile bin of each value, 0 to n_bins-1, ties kept together.

    Bin edges are the empirical quantiles of the finite values. Where many values are equal
    the bins are unequal in size; keeping equal values in one bin matters more here, because
    the bins are used to match a perturbation to others like it.
    """
    values = np.asarray(values, dtype=np.float64)
    finite = values[np.isfinite(values)]
    if len(finite) == 0:
        return np.zeros(len(values), dtype=np.int64)
    edges = np.quantile(finite, np.linspace(0.0, 1.0, int(n_bins) + 1)[1:-1])
    return np.searchsorted(np.unique(edges), values, side="right").astype(np.int64)


def matched_strata(*keys: Sequence[int]) -> tuple[np.ndarray, int]:
    """The cross of several integer keys as one stratum index per row, and the stratum count.

    Used for the Phase 1 null (cell-count decile x median-depth decile) and the Phase 2
    permutations (quantile bins of basal expression, cell count and median depth). An
    unmatched null mostly measures differences in cell count, which is why this exists.
    """
    if not keys:
        raise ValueError("matched_strata needs at least one key")
    stacked = np.stack([np.asarray(k, dtype=np.int64) for k in keys], axis=1)
    _, inverse = np.unique(stacked, axis=0, return_inverse=True)
    inverse = np.asarray(inverse).ravel()
    return inverse, int(inverse.max()) + 1 if len(inverse) else 0


def spearman_brown(r_half: float) -> float:
    """The Spearman-Brown prediction of a doubled test's reliability, 2r / (1 + r).

    Returns NaN at r <= 0, where the formula is a pole rather than a correction: a
    non-positive split-half agreement means the halves do not agree at all, and a negative
    "ceiling" worse than any achievable score is not a defensible number. This matches the
    rule the official scorer applies in its own ceiling, so the two are comparable.
    """
    r = float(r_half)
    if not math.isfinite(r) or r <= 0.0:
        return math.nan
    return 2.0 * r / (1.0 + r)


class CurveFit:
    """The result of a ladder fit: the curve, where it saturates, and whether to trust it.

    `asymptote` is the value the curve approaches as m grows; `predict(m)` evaluates it;
    `rmse` and `max_abs_residual` are in metric units; `n80` is the smallest ladder m at which
    the curve reaches 80 % of its asymptotic *gain*, and `valid` says whether the fit is good
    enough for its extrapolation to be reported rather than flagged.
    """

    __slots__ = ("kind", "max_abs_residual", "n_points", "params", "reason", "rmse", "valid")

    def __init__(self, kind: str, params: tuple[float, ...], rmse: float,
                 max_abs_residual: float, n_points: int, valid: bool, reason: str | None) -> None:
        self.kind, self.params, self.rmse = kind, params, float(rmse)
        self.max_abs_residual, self.n_points = float(max_abs_residual), int(n_points)
        self.valid, self.reason = bool(valid), reason

    def predict(self, m: float | np.ndarray) -> np.ndarray:
        """The fitted curve at per-side cell count `m`."""
        m = np.asarray(m, dtype=np.float64)
        if self.kind == "saturating":
            a, c = self.params
            return a * m / (m + c)
        a, b, c = self.params
        return a + b / (m + c)

    @property
    def asymptote(self) -> float:
        return float(self.params[0])

    def n80(self, ladder: Sequence[float]) -> float:
        """The smallest m on `ladder` reaching 80 % of the asymptotic gain, NaN if none does.

        For a saturating curve through the origin the gain is the asymptote itself, which is
        the spec's `f(m) >= 0.8 a`. For a decaying curve (MAE) the gain is measured from the
        curve's value at the smallest ladder point, so "80 % of the way there" means the same
        thing for a metric that falls as it does for one that rises.
        """
        grid = np.asarray(sorted(float(m) for m in ladder), dtype=np.float64)
        if len(grid) == 0:
            return math.nan
        values = self.predict(grid)
        start = 0.0 if self.kind == "saturating" else float(values[0])
        target = start + 0.8 * (self.asymptote - start)
        reached = values >= target if self.asymptote >= start else values <= target
        return float(grid[np.argmax(reached)]) if reached.any() else math.nan

    def as_dict(self) -> dict[str, object]:
        return {"fit_kind": self.kind, "fit_asymptote": self.asymptote, "fit_rmse": self.rmse,
                "fit_max_residual": self.max_abs_residual, "fit_points": self.n_points,
                "fit_valid": self.valid, "fit_reason": self.reason or ""}


#: A fit is flagged when its RMSE exceeds this share of the spread of the fitted values. A
#: ladder of five or six points that the curve cannot follow to within a tenth of its own
#: range is not a curve the extrapolation should be read off.
MAX_RELATIVE_RMSE = 0.10

#: Fewer points than this cannot distinguish a saturating curve from a straight line.
MIN_LADDER_POINTS = 3


def fit_saturating(m: Sequence[float], y: Sequence[float]) -> CurveFit:
    """Least squares fit of f(m) = a m / (m + c), the spec's form, in metric units.

    For a metric that rises towards a ceiling as cells are added. `a` is the ceiling.
    """
    return _fit(np.asarray(m, float), np.asarray(y, float), "saturating")


def fit_decaying(m: Sequence[float], y: Sequence[float]) -> CurveFit:
    """Least squares fit of f(m) = a + b / (m + c), in metric units.

    For MAE, which falls towards a floor as cells are added, so it has no zero at m = 0 and
    the spec's `a m / (m + c)` cannot describe it. `a` is the floor. No reliability-style
    correction is applied to the result: MAE is not a reliability coefficient.
    """
    return _fit(np.asarray(m, float), np.asarray(y, float), "decaying")


def _fit(m: np.ndarray, y: np.ndarray, kind: str) -> CurveFit:
    """The shared least-squares fit and its quality check."""
    keep = np.isfinite(m) & np.isfinite(y)
    m, y = m[keep], y[keep]
    nan = (math.nan,) * (2 if kind == "saturating" else 3)
    if len(m) < MIN_LADDER_POINTS:
        return CurveFit(kind, nan, math.nan, math.nan, len(m), False,
                        f"fewer than {MIN_LADDER_POINTS} ladder points")
    if len(np.unique(m)) < MIN_LADDER_POINTS:
        return CurveFit(kind, nan, math.nan, math.nan, len(m), False,
                        "ladder points are not distinct")
    scale = float(np.max(m))
    x = m / scale
    if kind == "saturating":
        def model(t: np.ndarray, a: float, c: float) -> np.ndarray:
            return a * t / (t + c)
        guess = [float(y[np.argmax(x)]) or 1.0, 0.5]
        bounds = ([-np.inf, 1e-9], [np.inf, np.inf])
    else:
        def model(t: np.ndarray, a: float, b: float, c: float) -> np.ndarray:
            return a + b / (t + c)
        span = float(y[np.argmin(x)] - y[np.argmax(x)])
        guess = [float(y[np.argmax(x)]), span * 0.5, 0.5]
        bounds = ([-np.inf, -np.inf, 1e-9], [np.inf, np.inf, np.inf])
    try:
        params, _ = optimize.curve_fit(model, x, y, p0=guess, bounds=bounds, maxfev=20000)
    except (RuntimeError, ValueError) as error:
        return CurveFit(kind, nan, math.nan, math.nan, len(m), False, f"fit failed: {error}")
    residuals = y - model(x, *params)
    rmse = float(np.sqrt(np.mean(residuals ** 2)))
    spread = float(np.max(y) - np.min(y))
    valid, reason = True, None
    if spread > 0 and rmse > MAX_RELATIVE_RMSE * spread:
        valid, reason = False, f"rmse {rmse:.4g} exceeds {MAX_RELATIVE_RMSE:g} of the range"
    rescaled = _rescale(kind, params, scale)
    return CurveFit(kind, rescaled, rmse, float(np.max(np.abs(residuals))), len(m), valid,
                    reason)


def _rescale(kind: str, params: np.ndarray, scale: float) -> tuple[float, ...]:
    """Parameters fitted on m / scale, expressed in the units of m."""
    if kind == "saturating":
        a, c = params
        return (float(a), float(c) * scale)
    a, b, c = params
    return (float(a), float(b) * scale, float(c) * scale)


def effective_rank(correlation: np.ndarray) -> tuple[float, float]:
    """(effective rank, condition number) of a correlation matrix.

    The effective rank is the participation ratio of the eigenvalues,
    `(sum l)^2 / sum l^2`: the number of directions the matrix really spans, which for a
    block of k mutually redundant features is near 1 however large k is. The eigenvalues come
    from the framework's `core.identifiability.spectrum`, so the Phase 2 pre-check and the
    framework's own identifiability task read the same spectrum.
    """
    values = np.asarray(spectrum(np.asarray(correlation, dtype=np.float64)).eigenvalues)
    positive = values[values > 0]
    if len(positive) == 0:
        return (0.0, math.inf)
    participation = float(positive.sum() ** 2 / np.square(positive).sum())
    condition = float(positive.max() / positive.min())
    return (participation, condition)
