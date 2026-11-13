"""Layer 4: catalog + defaults + manifest -> AnalysisSpecs.

Values are merged in this order, later winning: core defaults, adapter defaults, the manifest's
[analysis] table, each hypothesis's catalog entry (stratum, extra baseline, bundle, plant).
Every catalog hypothesis becomes a bundle named by the catalog, even with one component, so the
names in results are always catalog names.
"""
from __future__ import annotations

import dataclasses
from collections.abc import Mapping, Sequence
from typing import Any

from core.types import AnalysisSpec, InvalidSpec

from .contracts import HypothesisDef

DERIVED = ("bundles", "plants")          # set from the catalog, never from settings (DS-09)


def _core_defaults() -> dict[str, Any]:
    out = {}
    for f in dataclasses.fields(AnalysisSpec):
        if f.default is not dataclasses.MISSING:
            out[f.name] = f.default
        elif f.default_factory is not dataclasses.MISSING:
            out[f.name] = f.default_factory()
    return out


def merge_settings(analysis_defaults: Mapping[str, Any],
                   analysis: Mapping[str, Any]) -> dict[str, Any]:
    """Core AnalysisSpec defaults, then the adapter's, then the manifest's [analysis].
    InvalidSpec naming every key that is not an AnalysisSpec field the user may set."""
    settings = _core_defaults()
    allowed = set(settings) - set(DERIVED)
    unknown = [k for layer in (analysis_defaults, analysis) for k in layer if k not in allowed]
    if unknown:
        raise InvalidSpec("unknown analysis settings: " + ", ".join(repr(k) for k in unknown))
    settings.update(analysis_defaults)
    settings.update(analysis)
    return settings


def select(catalog: Sequence[HypothesisDef], settings: Mapping[str, Any]) -> list[HypothesisDef]:
    """The catalog entries named in settings["hypotheses"], in that order; all entries if none
    are named. InvalidSpec naming unknown names and listing the known ones."""
    by_name = {h.name: h for h in catalog}
    names = list(settings.get("hypotheses") or ())
    if not names:
        return list(catalog)
    unknown = [n for n in names if n not in by_name]
    if unknown:
        raise InvalidSpec("unknown hypotheses " + ", ".join(repr(n) for n in unknown)
                          + "; known: " + ", ".join(by_name))
    return [by_name[n] for n in dict.fromkeys(names)]


def group(selected: Sequence[HypothesisDef]) -> dict[tuple, list[HypothesisDef]]:
    """{(stratum, extra_baseline): entries}, groups in order of first appearance (the core takes
    one stratum and one baseline per spec)."""
    out: dict[tuple, list[HypothesisDef]] = {}
    for h in selected:
        out.setdefault((h.stratum, tuple(h.extra_baseline)), []).append(h)
    return out


def build(ds: Any, catalog: Sequence[HypothesisDef], analysis_defaults: Mapping[str, Any],
          analysis: Mapping[str, Any]) -> list[AnalysisSpec]:
    """One AnalysisSpec per group of the selected hypotheses."""
    settings = merge_settings(analysis_defaults, analysis)
    n_groups = len({u.group for u in ds.units})
    n_folds = settings.get("n_folds")
    n_folds = n_groups if n_folds is None else min(int(n_folds), n_groups)
    specs = []
    for (stratum, extra), entries in group(select(catalog, settings)).items():
        baseline = tuple(dict.fromkeys([*settings["baseline_covariates"], *extra]))
        fields = {k: v for k, v in settings.items() if k not in ("hypotheses", *DERIVED)}
        fields.update(
            hypotheses=tuple(h.name for h in entries),
            baseline_covariates=baseline,
            strata=stratum if stratum is not None else settings.get("strata"),
            n_folds=n_folds,
            bundles={h.name: h.components for h in entries},
            plants={h.name: h.plant(ds, float(settings["delta_star"]))
                    for h in entries if h.plant is not None})
        specs.append(AnalysisSpec(**fields))
    return specs


def spec_id(spec: AnalysisSpec) -> str:
    """The first 12 hex characters of the spec's content hash."""
    return spec.content_hash[:12]
