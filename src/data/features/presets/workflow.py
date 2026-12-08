"""Layer 2: the default feature spec of the workflow-runs adapter (`workflow_runs.default`).

Moved unchanged from `data.adapters.workflow` (separation spec 4.3). Hypotheses are BINARY or
CATEGORICAL on the failure position, so a coefficient is a change in the log-odds of failure:

    case.<attribute>          a case attribute: a boolean; a category (with two values,
                              "case.<attribute>=<rarer value>"; with up to max_levels, one
                              level per value but the most frequent); a number split at its
                              median, "case.<attribute>><median>"
    version                   which version ran, when the analysed runs hold more than one
    step.<pattern>            runs that show a step pattern: learned features of a learned
                              set (`data.learned`, scorer workflow_strand); the catalog offers
                              an entry for each one that exists

The covariate `outcome` (the position) is the baseline, the GLM's intercept.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

import numpy as np

from core import rng

from ... import featurekit as fk
from ... import steps
from ...adapters.workflow import CASE, STEP, VERSION, WorkflowRaw
from ...contracts import FeatureSet, HypothesisDef, UnitRecord
from ..base import register

PARAM_DEFAULTS: dict[str, Any] = {      # the feature params (separation spec 5.1)
    "max_levels": 12,               # a categorical attribute with more values is left out
}
# The feature-owned analysis defaults (separation spec 7.2).
ANALYSIS_DEFAULTS: dict[str, Any] = {
    "baseline_covariates": ("outcome",),
    "strata": None,
    "multiplicity": "HOLM",
    "delta_star": 0.5,              # log-odds of failure
}
# --- Features ----------------------------------------------------------------------------------

def _on_failure(flags: Sequence[bool], ids: Sequence[str]) -> Any:
    return fk.binary([np.array([0, int(f)]) for f in flags], ids)


def _levels(values: Sequence[str], ids: Sequence[str]) -> Any:
    """CATEGORICAL on the failure position, one level per value but the most frequent (the
    reference, coded -1); the success position is -1."""
    counts = Counter(values)
    reference = min(counts, key=lambda v: (-counts[v], v))
    levels = sorted(v for v in counts if v != reference)
    code = {v: k for k, v in enumerate(levels)}
    return fk.categorical([np.array([-1, code.get(v, -1)]) for v in values], len(levels), ids)


def attribute_features(name: str, values: Sequence[Any], ids: Sequence[str],
                       max_levels: int) -> tuple[dict[str, Any], str | None]:
    """({hypothesis name: Feature}, why the attribute gave none)."""
    if any(v is None for v in values):
        return {}, "missing for some runs"
    keys = [steps.value_key(v) for v in values]
    distinct = sorted(set(keys))
    if len(distinct) < 2:
        return {}, "constant"
    if all(isinstance(v, bool) for v in values):
        return {CASE + name: _on_failure(values, ids)}, None
    if all(isinstance(v, int | float) and not isinstance(v, bool) for v in values) \
            and len(distinct) > 2:
        x = np.asarray(values, dtype=np.float64)
        median = float(np.median(x))
        cut = x > median
        if cut.all() or not cut.any():
            return {}, "no split at the median"
        return {f"{CASE}{name}>{median:g}": _on_failure(cut.tolist(), ids)}, None
    if len(distinct) == 2:
        counts = Counter(keys)
        rarer = min(distinct, key=lambda d: (counts[d], d))
        return {f"{CASE}{name}={rarer}": _on_failure([k == rarer for k in keys], ids)}, None
    if len(distinct) > max_levels:
        return {}, f"{len(distinct)} values (at most {max_levels})"
    return {CASE + name: _levels(keys, ids)}, None


def features(raw: WorkflowRaw, records: Sequence[UnitRecord],
             params: Mapping[str, Any]) -> FeatureSet:
    """Covariate outcome; hypotheses case.*, version and step.* (module docstring); no strata.
    A hypothesis constant over the records is left out."""
    ids = [r.id for r in records]
    runs = [raw.runs[u] for u in ids]
    hypotheses: dict[str, Any] = {}
    for name in sorted({k for r in runs for k in r.attributes}):
        found, _ = attribute_features(name, [r.attributes.get(name) for r in runs], ids,
                                      int(params["max_levels"]))
        hypotheses.update(found)
    versions = [r.version for r in runs]
    if len(set(versions)) == 2:
        counts = Counter(versions)
        rarer = min(counts, key=lambda v: (counts[v], v))
        hypotheses[VERSION] = _on_failure([v == rarer for v in versions], ids)
    elif len(set(versions)) > 2:
        hypotheses[VERSION] = _levels(versions, ids)
    covariates = {"outcome": fk.categorical([np.array([0, 1])] * len(ids), 2, ids)}
    return FeatureSet(covariates=covariates, hypotheses=hypotheses, strata={})


# --- Catalog -----------------------------------------------------------------------------------

def _describe(name: str) -> str:
    if name == VERSION:
        return "which version of the workflow ran"
    if name.startswith(CASE):
        return f"the case attribute {name[len(CASE):]}"
    return f"runs that show the step pattern {name[len(STEP):]}"


def _plant(name: str):
    """(ds, delta) -> {name: coefficients}: a change of delta in the log-odds of failure for a
    binary hypothesis; for a categorical one, a centred random pattern whose log-odds change
    has population sd delta."""
    def plant(ds: Any, delta: float) -> dict[str, np.ndarray]:
        f = ds.feature(name)
        if f.kind == "BINARY":
            return {name: np.array([float(delta)])}
        return {name: fk.pattern(f, float(delta), rng.derive(0, "plant", name))}
    return plant


def _names(available: Any) -> Iterator[str]:
    try:
        found = sorted(available)
    except TypeError:               # a container that only answers `in` (every name)
        return iter(())
    return (n for n in found if n == VERSION or n.startswith((CASE, STEP)))


def catalog(params: Mapping[str, Any], available: Any) -> list[HypothesisDef]:
    """One entry per available hypothesis (they depend on the runs, so a container that only
    answers `in` lists none)."""
    return [HypothesisDef(name=n, components=(n,), plant=_plant(n), description=_describe(n))
            for n in _names(available)]


# --- The feature spec ---------------------------------------------------------------------------

class WorkflowDefault:
    name = "workflow_runs.default"
    version = "1.0.0"
    adapter = "workflow_runs"
    unit_contract = "builtin:workflow_runs:1.0.0"
    kind = "builtin"
    param_defaults: Mapping[str, Any] = PARAM_DEFAULTS
    analysis_defaults: Mapping[str, Any] = ANALYSIS_DEFAULTS

    def check_params(self, params: Mapping[str, Any]) -> list[str]:
        return [f"param max_levels = {params['max_levels']} is below 2"] if params[
            "max_levels"] < 2 else []

    def features(self, raw: WorkflowRaw, records: Sequence[UnitRecord],
                 loader_params: Mapping[str, Any], params: Mapping[str, Any]) -> FeatureSet:
        return features(raw, records, {**loader_params, **params})

    def catalog(self, loader_params: Mapping[str, Any], params: Mapping[str, Any],
                available: Any) -> list[HypothesisDef]:
        return catalog({**loader_params, **params}, available)


SPEC = register(WorkflowDefault(), default=True)
