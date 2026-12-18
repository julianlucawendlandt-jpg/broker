"""Running the recoverability core on the bicycle-theft hours.

Why the analysis runs in *passes*
---------------------------------
The hypotheses of this use case need two different nulls (see `features.NULL_FOR`): darkness and
twilight are exchanged between whole district-months (`UNITS`), the clock-defined night between
the hours inside one month (`POSITIONS`). One `AnalysisSpec` carries one null, so the core runs
once per null and the verdicts are collected; Holm's correction applies inside a pass, over the
hypotheses that share a null.

What the core is asked for
--------------------------
With one independent replicate per district-month the evidence comes from held-out **districts**
(`evidence = GROUPS`). The read-depth forecast (T6) and the design task (T11) are then
`NOT_APPLICABLE` and the resolution sweep (T8) has no replicate pair -- which is why
`dataset.YEARS` exists: there the two published years are two measurements of the same monthly
profile.

The knob that matters here is not a setting of the core at all: it is `--max-hours`, how sharply
a record must pin the hour down to be counted. `sharpness_curve` runs the same analysis at
several values of it, which is the data-quality ablation this use case is about.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from berlinlib.cache import Cache
from core import planner
from core.types import AnalysisSpec, Dispersion, ReplicatedCounts, ResolutionResult, Verdict

from . import dataset, features

#: Defaults chosen so that one run is honest first and quick second.
DEFAULTS = {
    "evidence": "GROUPS",    # held-out districts; "REPLICATES" where years are repetitions
    "baseline": (features.DAY_PART,),
    "alpha": 0.05,
    "power_target": 0.8,
    "delta_star": 0.25,      # a log-ratio of 0.25 between a dark and a light hour
    "n_folds": 5,
    "n_perm": 199,
    "n_boot": 200,
    "n_sim": 20,
    "min_total": 20,         # a district-month with fewer sharp thefts says little
    "prior_sd": 1.0,
    "bin_widths": (1, 2, 3, 4, 6),      # hour grids the resolution sweep compares
    "agreement_threshold": 0.5,
    "seed": 20261215,
}

QUICK = {**DEFAULTS, "n_perm": 59, "n_sim": 10, "n_boot": 100}


@dataclass(frozen=True)
class Pass:
    """One run of the core: a null, its stratum, and the hypotheses tested against it."""
    null: str
    strata: str | None
    hypotheses: tuple

    @property
    def name(self) -> str:
        return f"{self.null}/{self.strata or 'ohne Schichten'}"


def passes(names: Sequence[str]) -> list[Pass]:
    """The hypotheses grouped by the null they have to be tested against, in a stable order."""
    if not names:
        return [Pass(null="POSITIONS", strata=None, hypotheses=())]
    grouped: dict[tuple[str, str | None], list[str]] = {}
    for name in names:
        key = features.NULL_FOR.get(name, ("UNITS", None))
        grouped.setdefault(key, []).append(name)
    return [Pass(null=null, strata=stratum, hypotheses=tuple(members))
            for (null, stratum), members in sorted(grouped.items())]


def spec_for(step: Pass, settings: Mapping[str, object]) -> AnalysisSpec:
    """The `AnalysisSpec` of one pass."""
    return AnalysisSpec(
        hypotheses=step.hypotheses,
        baseline_covariates=tuple(settings["baseline"]),   # type: ignore[arg-type]
        strata=step.strata,
        evidence=str(settings["evidence"]),
        null=step.null,
        multiplicity="HOLM",
        delta_star=float(settings["delta_star"]),
        alpha=float(settings["alpha"]),
        power_target=float(settings["power_target"]),
        n_folds=int(settings["n_folds"]),
        n_perm=int(settings["n_perm"]),
        n_boot=int(settings["n_boot"]),
        n_sim=int(settings["n_sim"]),
        min_total=int(settings["min_total"]),
        prior_sd=float(settings["prior_sd"]),
        bin_widths=tuple(settings["bin_widths"]),          # type: ignore[arg-type]
        agreement_threshold=float(settings["agreement_threshold"]),
        seed=int(settings["seed"]),
    )


@dataclass
class AnalysisResult:
    """Every pass's result, and the verdicts collected across them."""
    results: list = field(default_factory=list)        # [(Pass, AnalysisSpec, ResultSet)]
    verdicts: dict = field(default_factory=dict)       # hypothesis -> Verdict
    leverages: list = field(default_factory=list)      # berlinlib.leverage.Leverage
    settings: dict = field(default_factory=dict)

    @property
    def hypotheses(self) -> tuple[str, ...]:
        return tuple(self.verdicts)

    def dispersion(self) -> Dispersion | None:
        for _step, _spec, result in self.results:
            outcome = result.outcomes.get(("T3", None))
            if outcome is not None and outcome.status == "RAN":
                return outcome.value
        return None

    def resolution(self) -> ResolutionResult | None:
        for _step, _spec, result in self.results:
            outcome = result.outcomes.get(("T8", None))
            if outcome is not None and outcome.status == "RAN":
                return outcome.value
        return None

    def provenance(self) -> dict:
        return {f"pass_{step.null}": {"spec": spec.content_hash,
                                      "dataset": result.provenance["dataset"],
                                      "core_version": result.provenance["core_version"]}
                for step, spec, result in self.results}


def analyse(data: ReplicatedCounts, names: Sequence[str], *,
            settings: Mapping[str, object] | None = None,
            on_event: object = None) -> AnalysisResult:
    """Run one pass per null and collect the verdicts."""
    merged = {**DEFAULTS, **dict(settings or {})}
    out = AnalysisResult(settings=dict(merged))
    out.leverages = features.leverages(dict(data.hypotheses), dict(data.strata), names)
    for step in passes(names):
        spec = spec_for(step, merged)
        result = planner.run(data, spec, on_event)      # type: ignore[arg-type]
        out.results.append((step, spec, result))
        for name in step.hypotheses:
            outcome = result.outcomes.get(("T10", name))
            if outcome is not None and outcome.status == "RAN":
                out.verdicts[name] = outcome.value
    return out


# --- the ablation this use case is about -------------------------------------------------------

SHARPNESS_HEADER = ("max_stunden", "gezaehlt", "anteil_scharf", "einheiten", "bezirke",
                    "hypothese", "verdict", "ampel", "vorhersagegewinn", "p", "trennschaerfe")

#: The period widths the curve compares: exact hour, two hours, a quarter of a day, half a day,
#: a whole day, and everything the file holds.
SHARPNESS = (0, 1, 2, 6, 12, 24, 72)


@dataclass(frozen=True)
class SharpnessStep:
    """One point of the sharpness curve: the same analysis on sharper or vaguer records."""
    max_hours: int
    counted: int
    sharp_share: float
    units: int
    districts: int
    verdicts: Mapping[str, Verdict]

    def as_rows(self) -> list[list[object]]:
        from berlinlib import verdicts as lights
        rows = []
        for name, verdict in sorted(self.verdicts.items()):
            light = lights.light(verdict)
            evidence = verdict.evidence
            rows.append([self.max_hours, self.counted, self.sharp_share, self.units,
                         self.districts, name, verdict.label, light.label,
                         evidence.get("g_rw", ""), evidence.get("p", ""),
                         evidence.get("power", "")])
        return rows


def sharpness_curve(cache: Cache, names: Sequence[str], *,
                    widths: Sequence[int] = SHARPNESS,
                    settings: Mapping[str, object] | None = None,
                    districts: Sequence[str] | None = None,
                    cutoff_days: int = dataset.CUTOFF_DAYS,
                    reading: object = None,
                    on_step: object = None) -> list[SharpnessStep]:
    """The same analysis at several period widths.

    This is the question the use case exists for: does the answer depend on how vague a record
    is allowed to be? A verdict that survives from one hour to twelve is a statement about the
    city; one that appears only once vague records are included is a statement about the
    records.
    """
    merged = {**DEFAULTS, **dict(settings or {})}
    out = []
    for width in widths:
        built = dataset.build_panel(cache, design=dataset.MONTHS, max_hours=width,
                                    cutoff_days=cutoff_days, districts=districts,
                                    min_total=int(merged["min_total"]),
                                    reading=reading)      # type: ignore[arg-type]
        if not built.unit_ids:
            continue
        feature_set = features.build(built.units, built.unit_ids, wanted=names)
        data = built.build(covariates=feature_set.covariates,
                           hypotheses=feature_set.hypotheses,
                           provenance={"use_case": "uc3_fahrraddiebstahl",
                                       "max_hours": width})
        result = analyse(data, list(feature_set.hypotheses), settings=merged)
        step = SharpnessStep(max_hours=width, counted=built.report.counted,
                             sharp_share=built.report.sharp_share,
                             units=built.report.units,
                             districts=built.report.districts_used,
                             verdicts=dict(result.verdicts))
        out.append(step)
        if on_step is not None:
            on_step(step)                                 # type: ignore[operator]
    return out
