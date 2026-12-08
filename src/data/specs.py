"""Layer 4: catalog + defaults + manifest -> AnalysisSpecs.

Values are merged in this order, later winning: core defaults, the adapter's defaults, the
feature spec's defaults (`materialize.defaults`), the manifest's [analysis] table, the request's
settings, each hypothesis's catalog entry (stratum, extra baseline, bundle, plant). Every catalog
hypothesis becomes a bundle named by the catalog, even with one component, so the names in
results are always catalog names.

Roles (separation spec 7.3, 7.4): a hypothesis name that is not a catalog entry may name a
feature whose roles hold "hypothesis" (an ad hoc entry without a plant); baseline covariates
must hold "covariate"; no feature is both baseline and hypothesis component of one spec.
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


ROLES = frozenset({"covariate", "hypothesis"})


def default_roles(ds: Any) -> dict[str, frozenset]:
    """The roles when a build gives none (7.3): covariate for a covariate, both for a
    hypothesis feature."""
    out = {n: frozenset({"covariate"}) for n in ds.covariates}
    out.update({n: ROLES for n in ds.hypotheses})
    return out


def select(catalog: Sequence[HypothesisDef], settings: Mapping[str, Any],
           roles: Mapping[str, Any] | None = None) -> list[HypothesisDef]:
    """The entries named in settings["hypotheses"], in that order: a catalog entry, else an ad
    hoc entry (no plant) for a feature whose roles hold "hypothesis"; all catalog entries if
    none are named. InvalidSpec naming the unknown names and listing the catalog names and the
    hypothesis-capable features."""
    by_name = {h.name: h for h in catalog}
    names = list(settings.get("hypotheses") or ())
    if not names:
        return list(catalog)
    capable = sorted(n for n, r in (roles or {}).items() if "hypothesis" in r)
    unknown = [n for n in names if n not in by_name and n not in capable]
    if unknown:
        raise InvalidSpec("unknown hypotheses " + ", ".join(repr(n) for n in unknown)
                          + "; known: " + ", ".join(by_name)
                          + ("; hypothesis-capable features: " + ", ".join(capable)
                             if capable else ""))
    return [by_name.get(n) or HypothesisDef(name=n, components=(n,), plant=None,
                                            description="ad hoc: the feature " + n)
            for n in dict.fromkeys(names)]


def check_roles(entries: Sequence[HypothesisDef], baseline: Sequence[str],
                roles: Mapping[str, Any]) -> None:
    """InvalidSpec unless every baseline name may be a covariate and no feature is both in
    the baseline and a hypothesis component (7.4 steps 2 and 3)."""
    for name in baseline:
        if name in roles and "covariate" not in roles[name]:
            raise InvalidSpec(f"{name} may not be a baseline covariate")
    both = sorted(set(baseline) & {c for h in entries for c in h.components})
    if both:
        raise InvalidSpec("in the baseline and a hypothesis component at once: "
                          + ", ".join(both))


def group(selected: Sequence[HypothesisDef]) -> dict[tuple, list[HypothesisDef]]:
    """{(stratum, extra_baseline): entries}, groups in order of first appearance (the core takes
    one stratum and one baseline per spec)."""
    out: dict[tuple, list[HypothesisDef]] = {}
    for h in selected:
        out.setdefault((h.stratum, tuple(h.extra_baseline)), []).append(h)
    return out


def build(ds: Any, catalog: Sequence[HypothesisDef], analysis_defaults: Mapping[str, Any],
          analysis: Mapping[str, Any],
          roles: Mapping[str, Any] | None = None) -> list[AnalysisSpec]:
    """One AnalysisSpec per group of the selected hypotheses. `roles`: each feature's allowed
    roles (`BuildResult.roles`; None: `default_roles(ds)`)."""
    roles = default_roles(ds) if roles is None else roles
    settings = merge_settings(analysis_defaults, analysis)
    n_groups = len({u.group for u in ds.units})
    n_folds = settings.get("n_folds")
    n_folds = n_groups if n_folds is None else min(int(n_folds), n_groups)
    specs = []
    for (stratum, extra), entries in group(select(catalog, settings, roles)).items():
        baseline = tuple(dict.fromkeys([*settings["baseline_covariates"], *extra]))
        check_roles(entries, baseline, roles)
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
