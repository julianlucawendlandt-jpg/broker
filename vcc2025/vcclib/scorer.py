"""Layer 3: the adapter to the official scorer. The only source of metric values here.

Every metric value in this analysis is produced by `cell-eval` at a pinned version. The three
challenge metrics are *not* reimplemented, and there is no fallback that computes them if the
package is missing: a ceiling computed with a reimplemented metric is not comparable to a
leaderboard score, which would destroy the purpose of the exercise. When the pinned scorer is
not installed, `require_scorer` raises and the phase stops.

What the adapter adds over calling `MetricsEvaluator` directly:

* a version gate, so a silent upgrade of the scorer cannot change published numbers;
* the metric registry — which column is which challenge metric, and which way is better —
  recorded in one place and written into every output row;
* an `official` flag on every result. A test may supply its own `Scorer`; what it may not do
  is produce a table that looks official. Results carrying `official = false` are marked as
  such in every table and in the manifest.

The scorer is handed cell-level data and computes its own pseudobulk and its own differential
expression internally, so the normalisation question ("what does the scorer apply?") is
answered by not pre-empting it: raw integer counts go in, exactly as a real submission's do,
and the scorer normalises both sides identically.
"""
from __future__ import annotations

import contextlib
import importlib.metadata
import io
import math
import os
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np

from .errors import ScorerFailed, ScorerUnavailable

#: The pinned scorer. Changing this invalidates every number produced before the change; it is
#: recorded in each run's manifest and in each output row's `scorer_version`.
PINNED_PACKAGE = "cell-eval"
PINNED_VERSION = "0.8.2"

#: The profile whose metrics are the challenge's three. `cell_eval`'s own `VCC_METRICS`.
PROFILE = "vcc"

#: The defaults of the released data: `obs` names the perturbed gene `target_gene`, and the
#: non-targeting controls carry exactly `non-targeting`.
PERT_COL = "target_gene"
CONTROL_PERT = "non-targeting"


@dataclass(frozen=True)
class Metric:
    """One challenge metric: the scorer's own column name, and which way is better."""

    key: str
    label: str
    higher_is_better: bool
    best_possible: float = math.inf

    @property
    def sign(self) -> float:
        """+1 where a larger value is better, -1 where a smaller one is."""
        return 1.0 if self.higher_is_better else -1.0

    @property
    def short(self) -> str:
        """The challenge's own abbreviation, for anything a person reads."""
        return self.label

    def is_saturated(self, value: float, tolerance: float = 1e-9) -> bool:
        """Whether a measured value has already reached the metric's best attainable value.

        This is not a rare edge case in a split-half arena. DES and PDS are both bounded at
        1.0, and PDS in particular is a *discrimination* metric: asked to tell one half of a
        perturbation's own cells from the other 144 perturbations' truths, it gets the answer
        right for most perturbations, so the half-size value is exactly 1.0. There is no
        headroom left to extrapolate into, and a curve fitted to a saturated value has an
        unidentifiable asymptote.
        """
        if not math.isfinite(self.best_possible) or not math.isfinite(value):
            return False
        return (value >= self.best_possible - tolerance if self.higher_is_better
                else value <= self.best_possible + tolerance)

    def clamp(self, value: float) -> float:
        """`value` brought inside the metric's attainable range."""
        if not math.isfinite(value) or not math.isfinite(self.best_possible):
            return value
        return (min(value, self.best_possible) if self.higher_is_better
                else max(value, self.best_possible))


#: The three challenge metrics, keyed by the column the scorer emits. `discrimination_score_l1`
#: is already reported as 1 - normalised rank by the scorer, so it is higher-is-better and must
#: not be flipped again; `mae` is the only lower-is-better metric of the three.
#: `best_possible` is the metric's attainable bound, and it is load-bearing: DES is a share of
#: the true DE genes recovered and PDS is 1 - a normalised rank, so both are capped at 1.0, and
#: an extrapolated ceiling above that is an artefact of the curve fit rather than a measurement.
#: MAE has no useful lower bound other than 0, which no finite data reaches, so it is left at
#: 0.0 and `is_saturated` is effectively never true for it.
METRICS: tuple[Metric, ...] = (
    Metric("overlap_at_N", "DES", True, best_possible=1.0),
    Metric("discrimination_score_l1", "PDS", True, best_possible=1.0),
    Metric("mae", "MAE", False, best_possible=0.0),
)

METRIC_KEYS: tuple[str, ...] = tuple(m.key for m in METRICS)
BY_KEY: Mapping[str, Metric] = {m.key: m for m in METRICS}


def metric(key: str) -> Metric:
    """The metric with this column name."""
    try:
        return BY_KEY[key]
    except KeyError:
        raise ScorerFailed("metric lookup", f"unknown metric {key!r}; this analysis reports "
                                            f"{', '.join(METRIC_KEYS)}") from None


def installed_version() -> str | None:
    """The installed scorer version, or None if the package is absent."""
    try:
        return importlib.metadata.version(PINNED_PACKAGE)
    except importlib.metadata.PackageNotFoundError:
        return None


def require_scorer() -> str:
    """The installed version, raising `ScorerUnavailable` unless it is the pinned one."""
    found = installed_version()
    install = f"pip install '{PINNED_PACKAGE}=={PINNED_VERSION}'"
    if found is None:
        raise ScorerUnavailable(
            f"{PINNED_PACKAGE} is not installed, and this analysis never computes a challenge "
            "metric itself", install)
    if found != PINNED_VERSION:
        raise ScorerUnavailable(
            f"{PINNED_PACKAGE} {found} is installed but this analysis is pinned to "
            f"{PINNED_VERSION}; a different scorer version is a different measurement",
            f"{install}, or change PINNED_VERSION and re-run every phase")
    return found


@dataclass(frozen=True)
class ScoreTable:
    """Per-perturbation metric values from one scorer call.

    `values[metric][perturbation]`. `official` is False for any table not produced by the
    pinned official scorer; it travels into every output row so no result can be mistaken for
    a comparable one.
    """

    values: Mapping[str, Mapping[str, float]]
    scorer: str
    version: str
    official: bool
    call: str = ""

    @property
    def perturbations(self) -> tuple[str, ...]:
        for by_pert in self.values.values():
            return tuple(sorted(by_pert))
        return ()

    @property
    def metrics(self) -> tuple[str, ...]:
        return tuple(k for k in METRIC_KEYS if k in self.values)

    def value(self, metric_key: str, perturbation: str) -> float:
        """One cell of the table; NaN where the scorer produced no value."""
        return float(self.values.get(metric_key, {}).get(perturbation, np.nan))

    def column(self, metric_key: str, perturbations: Sequence[str] | None = None) -> np.ndarray:
        """One metric over the given perturbations (all of them, in order, by default)."""
        keys = self.perturbations if perturbations is None else perturbations
        return np.array([self.value(metric_key, p) for p in keys], dtype=np.float64)

    def provenance(self) -> dict[str, Any]:
        """What every output row records about where its numbers came from."""
        return {"scorer": self.scorer, "scorer_version": self.version,
                "scorer_official": self.official}


class Scorer(Protocol):
    """What a phase needs of a scorer. Only `CellEvalScorer` is wired in production."""

    official: bool

    def score(self, pred: Any, real: Any, call: str = "") -> ScoreTable:
        """Score a complete pseudo-submission: `pred` against `real`, both cell-level."""
        ...


class CellEvalScorer:
    """The official scorer at the pinned version.

    `pred` and `real` are cell-level `AnnData` objects with the same perturbation set, the same
    `var_names` in the same order, and the control label present in both. Both are passed whole
    in one call, exactly as a real submission would be scored, because the discrimination
    metric's value for one perturbation depends on how distinguishable it is from the others'
    truths and cannot be computed for one perturbation alone.
    """

    official = True

    def __init__(self, pert_col: str = PERT_COL, control_pert: str = CONTROL_PERT,
                 num_threads: int = 1, quiet: bool = True,
                 pdex_kwargs: Mapping[str, Any] | None = None) -> None:
        self.version = require_scorer()
        self.pert_col, self.control_pert = pert_col, control_pert
        self.num_threads, self.quiet = int(num_threads), bool(quiet)
        self.pdex_kwargs = dict(pdex_kwargs) if pdex_kwargs else None

    def score(self, pred: Any, real: Any, call: str = "") -> ScoreTable:
        """Score one pseudo-submission and return its per-perturbation values."""
        from cell_eval import MetricsEvaluator

        outdir = tempfile.mkdtemp(prefix="cell-eval-")
        try:
            with _maybe_quiet(self.quiet):
                evaluator = MetricsEvaluator(
                    adata_pred=pred, adata_real=real, control_pert=self.control_pert,
                    pert_col=self.pert_col, num_threads=self.num_threads, outdir=outdir,
                    pdex_kwargs=self.pdex_kwargs)
                results, _aggregate = evaluator.compute(profile=PROFILE, write_csv=False)
        except Exception as error:
            raise ScorerFailed(call or "cell-eval run",
                               f"{type(error).__name__}: {error}") from error
        finally:
            shutil.rmtree(outdir, ignore_errors=True)
        return self._read(results, call)

    def _read(self, results: Any, call: str) -> ScoreTable:
        """The scorer's polars frame as a `ScoreTable`, checked against the metric registry."""
        columns = list(results.columns)
        if "perturbation" not in columns:
            raise ScorerFailed(call or "cell-eval run",
                               f"no 'perturbation' column in the result; got {columns}")
        missing = [k for k in METRIC_KEYS if k not in columns]
        if missing:
            raise ScorerFailed(call or "cell-eval run",
                               f"profile {PROFILE!r} did not emit {missing}; got {columns}")
        names = [str(p) for p in results["perturbation"].to_list()]
        values = {key: dict(zip(names, (float(v) if v is not None else np.nan
                                        for v in results[key].to_list()), strict=True))
                  for key in METRIC_KEYS}
        return ScoreTable(values=values, scorer=PINNED_PACKAGE, version=self.version,
                          official=True, call=call)


@contextlib.contextmanager
def _maybe_quiet(quiet: bool) -> Any:
    """Swallow the scorer's progress bars and log lines when running hundreds of calls.

    Only stderr is redirected, and only around the call; an exception still carries its
    message, because it is raised rather than printed.
    """
    if not quiet:
        yield
        return
    previous = os.environ.get("TQDM_DISABLE")
    os.environ["TQDM_DISABLE"] = "1"
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            yield
    finally:
        if previous is None:
            os.environ.pop("TQDM_DISABLE", None)
        else:
            os.environ["TQDM_DISABLE"] = previous
