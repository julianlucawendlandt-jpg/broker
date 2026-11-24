"""Layer 4: the only entry point. `analyse(data, spec)` checks the spec against the data, then
computes every version summary, slice rate, slice finding and comparison into one EvalReport.

A finding or comparison whose computation raises is NOT_EVALUATED with reason
"FAILED: <error>"; the others still run.
"""
from __future__ import annotations

import itertools
from collections.abc import Callable
from typing import Any

from core.types import FrozenMap, Verdict

from . import __version__, compare, rates, runfeatures, slices, stats, verdict
from .types import (
    OVERALL,
    Comparison,
    EvalData,
    EvalReport,
    EvalSpec,
    InvalidEvalSpec,
    SliceFinding,
)


def check(data: EvalData, spec: EvalSpec) -> None:
    """InvalidEvalSpec listing every slice, run feature or version the spec names and the data
    lacks (the baseline takes slices only)."""
    problems = []
    for name in spec.hypotheses or ():
        if name not in data.slices and name not in data.features:
            problems.append(f"the data has no slice or run feature {name!r}")
    for name in spec.baseline:
        if name not in data.slices:
            problems.append(f"the data has no slice {name!r}")
    for v in (*(spec.versions or ()), *(x for pair in spec.comparisons or () for x in pair)):
        if v not in data.versions:
            problems.append(f"the data has no version {v!r}")
    overlap = set(spec.hypotheses or ()) & set(spec.baseline)
    if overlap:
        problems.append(f"slices both tested and in the baseline: {sorted(overlap)}")
    if problems:
        raise InvalidEvalSpec(sorted(set(problems)))


def hypotheses(data: EvalData, spec: EvalSpec) -> list[str]:
    """The slices and run features to test (default: all of them), baseline slices left out."""
    names = (spec.hypotheses if spec.hypotheses is not None
             else (*data.slices, *data.features))
    return [h for h in names if h not in spec.baseline]


def _evidence(data: EvalData, version: str, h: str, spec: EvalSpec, alpha_eff: float,
              n_perm: int) -> dict[str, Any]:
    if h in data.features:
        return runfeatures.evidence(data, version, h, spec, alpha_eff, n_perm)
    return slices.evidence(data, version, h, spec, alpha_eff, n_perm)


def comparisons(data: EvalData, spec: EvalSpec) -> list[tuple[str, str]]:
    if spec.comparisons is not None:
        return list(spec.comparisons)
    return list(itertools.pairwise(data.versions))


def _guard(fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        return fn()
    except Exception as err:            # noqa: BLE001 - isolate the failure, keep going
        return {"status": f"FAILED: {type(err).__name__}: {err}"}


def _adjusted(evidence: list[dict[str, Any]], spec: EvalSpec) -> list[float | None]:
    raw = [e["p"] if e["status"] == "EVALUATED" else float("nan") for e in evidence]
    if spec.multiplicity == "NONE":
        return [None if e["status"] != "EVALUATED" else e["p"] for e in evidence]
    adj = stats.holm(raw)
    return [None if e["status"] != "EVALUATED" else adj[i] for i, e in enumerate(evidence)]


def _alpha(spec: EvalSpec, m: int) -> float:
    """The level power is computed at: alpha / m under Holm (the level the smallest p must
    reach, so a "ruled out" stays valid after the adjustment), alpha otherwise."""
    return spec.alpha / max(m, 1) if spec.multiplicity == "HOLM" else spec.alpha


def analyse(data: EvalData, spec: EvalSpec,
            on_progress: Callable[[str], Any] | None = None) -> EvalReport:
    check(data, spec)

    def progress(text: str) -> None:
        if on_progress is not None:
            on_progress(text)

    versions = list(spec.versions) if spec.versions is not None else list(data.versions)
    names = hypotheses(data, spec)
    slice_names = [h for h in names if h in data.slices]
    summaries = [rates.summary(data, v, spec.n_boot, spec.seed) for v in data.versions]
    slice_rates = [rates.slice_rate(data, v, h, spec.n_boot, spec.seed)
                   for v in versions for h in slice_names]

    findings = []
    m = len(names)
    alpha_eff, n_perm = _alpha(spec, m), slices.n_perm_for(spec, m)
    for v in versions:
        evidence = []
        for h in names:
            progress(f"slice {v} {h}")
            evidence.append(_guard(lambda v=v, h=h: _evidence(data, v, h, spec, alpha_eff,
                                                              n_perm)))
        for h, ev, p_adj in zip(names, evidence, _adjusted(evidence, spec), strict=True):
            findings.append(SliceFinding(version=v, slice=h,
                                         verdict=_decide(verdict.slice_finding, ev, p_adj, spec)))

    # Two families per comparison: the overall change is the primary test, at alpha; the
    # slices are a second family, Holm-adjusted among themselves. Run features are not compared
    # (they describe runs, not the cases both versions share).
    results = []
    for ref, cand in comparisons(data, spec):
        for family in ([OVERALL], slice_names):
            if not family:
                continue
            alpha_c, n_perm_c = _alpha(spec, len(family)), slices.n_perm_for(spec, len(family))
            evidence = []
            for scope in family:
                progress(f"compare {ref} -> {cand} {scope}")
                evidence.append(_guard(lambda s=scope, a=ref, b=cand, al=alpha_c, n=n_perm_c:
                                       compare.evidence(data, a, b, s, spec, al, n)))
            for scope, ev, p_adj in zip(family, evidence, _adjusted(evidence, spec),
                                        strict=True):
                results.append(Comparison(reference=ref, candidate=cand, scope=scope,
                                          verdict=_decide(verdict.comparison, ev, p_adj, spec)))

    return EvalReport(provenance={"data": data.content_hash, "spec": spec.content_hash,
                                  "evalcore_version": __version__,
                                  "source": FrozenMap(data.source)},
                      summaries=summaries, rates=slice_rates, findings=findings,
                      comparisons=results)


def _decide(rule: Callable[..., Verdict], evidence: dict[str, Any], p_adj: float | None,
            spec: EvalSpec) -> Verdict:
    if evidence["status"].startswith("FAILED"):
        return Verdict(label="NOT_EVALUATED", reason=evidence["status"], modifiers=frozenset(),
                       evidence=FrozenMap({}))
    return rule(evidence, p_adj, spec)
