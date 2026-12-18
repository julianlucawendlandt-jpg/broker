"""Running the recoverability core on the age profiles of Berlin's planning rooms.

Why the analysis runs in *passes*
---------------------------------
The hypotheses of this use case need two different nulls (`features.NULL_FOR`): the band width is
the same array in every unit and can only be exchanged between positions (`POSITIONS`), the two
neighbourhood profiles differ per unit and can only be exchanged between units (`UNITS`). One
`AnalysisSpec` carries one null and one baseline, so the core runs once per (null, stratum,
baseline) group and the verdicts are collected; Holm's correction applies inside a pass, over the
hypotheses that share a null.

What the core is asked for
--------------------------
With one replicate per planning room the evidence comes from held-out **districts**
(`evidence = GROUPS`); the read-depth forecast (T6) and the design task (T11) are then
`NOT_APPLICABLE` and the resolution sweep (T8) has no replicate pair. That is what the
`REGIONEN` design is for: there the two halves of a Bezirksregion are two readings of the same
age profile, which is where the dispersion between repetitions and the resolution of the age
axis come from.

The ablation this use case is about
-----------------------------------
`neighbourhood_curve` repeats the whole analysis with the neighbourhood read at one level of the
LOR hierarchy after another -- Bezirksregion, Prognoseraum, district. The question is not whether
age profiles resemble their surroundings (they do) but **how far that resemblance reaches**: a
hypothesis that is recoverable from the Bezirksregion and absent from the district says the
neighbourhood is small, and a dashboard that averages over districts is averaging it away.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from berlinlib.errors import DataProblem
from core import planner
from core.types import AnalysisSpec, Dispersion, ReplicatedCounts, ResolutionResult, Verdict

from . import dataset, features, sources

#: Defaults chosen so that one run is honest first and quick second.
DEFAULTS = {
    "evidence": "GROUPS",    # held-out districts; "REPLICATES" where the halves are readings
    "alpha": 0.05,
    "power_target": 0.8,
    "delta_star": 0.25,      # a log-ratio of 0.25 between two age bands
    "n_folds": 5,
    "n_perm": 199,
    "n_boot": 200,
    "n_sim": 20,
    "min_total": dataset.MIN_TOTAL,
    "prior_sd": 1.0,
    "bin_widths": (1, 2, 4, 8),      # age grids the resolution sweep compares
    "agreement_threshold": 0.5,
    "seed": 20261215,
}

QUICK = {**DEFAULTS, "n_perm": 59, "n_sim": 10, "n_boot": 100}


@dataclass(frozen=True)
class Pass:
    """One run of the core: a null, its stratum, a baseline, and the hypotheses that share them."""
    null: str
    strata: str | None
    baseline: tuple
    hypotheses: tuple

    @property
    def name(self) -> str:
        return f"{self.null}/{self.strata or 'ohne Schichten'}/{'+'.join(self.baseline) or '-'}"


def passes(names: Sequence[str],
           baseline_for: Mapping[str, tuple] | None = None) -> list[Pass]:
    """The hypotheses grouped by the null *and* the baseline they have to be tested against."""
    baselines = dict(baseline_for or features.BASELINE_FOR)
    if not names:
        return [Pass(null="UNITS", strata=None, baseline=(features.COARSE_CLASS,),
                     hypotheses=())]
    grouped: dict[tuple[str, str | None, tuple], list[str]] = {}
    for name in names:
        null, stratum = features.NULL_FOR.get(name, ("UNITS", None))
        baseline = tuple(baselines.get(name, (features.COARSE_CLASS,)))
        grouped.setdefault((null, stratum, baseline), []).append(name)
    return [Pass(null=null, strata=stratum, baseline=baseline, hypotheses=tuple(members))
            for (null, stratum, baseline), members in sorted(grouped.items())]


def spec_for(step: Pass, settings: Mapping[str, object]) -> AnalysisSpec:
    """The `AnalysisSpec` of one pass."""
    return AnalysisSpec(
        hypotheses=step.hypotheses,
        baseline_covariates=tuple(step.baseline),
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

    def _outcome(self, task: str) -> object | None:
        for _step, _spec, result in self.results:
            outcome = result.outcomes.get((task, None))
            if outcome is not None and outcome.status == "RAN":
                return outcome.value
        return None

    def dispersion(self) -> Dispersion | None:
        return self._outcome("T3")                     # type: ignore[return-value]

    def resolution(self) -> ResolutionResult | None:
        return self._outcome("T8")                     # type: ignore[return-value]

    def provenance(self) -> dict:
        return {f"pass_{step.name}": {"spec": spec.content_hash,
                                      "dataset": result.provenance["dataset"],
                                      "core_version": result.provenance["core_version"]}
                for step, spec, result in self.results}


def analyse(data: ReplicatedCounts, names: Sequence[str], *,
            baseline_for: Mapping[str, tuple] | None = None,
            settings: Mapping[str, object] | None = None,
            on_event: object = None) -> AnalysisResult:
    """Run one pass per (null, baseline) group and collect the verdicts."""
    merged = {**DEFAULTS, **dict(settings or {})}
    out = AnalysisResult(settings=dict(merged))
    out.leverages = features.leverages(dict(data.hypotheses), dict(data.strata), names)
    for step in passes(names, baseline_for):
        spec = spec_for(step, merged)
        result = planner.run(data, spec, on_event)      # type: ignore[arg-type]
        out.results.append((step, spec, result))
        for name in step.hypotheses:
            outcome = result.outcomes.get(("T10", name))
            if outcome is not None and outcome.status == "RAN":
                out.verdicts[name] = outcome.value
    return out


def prepare(read: sources.Reading, *, design: str = dataset.RAEUME,
            districts: Sequence[str] | None = None, level: int | None = None,
            min_total: int = dataset.MIN_TOTAL,
            wanted: Sequence[str] = features.ALL_HYPOTHESES,
            ) -> tuple[ReplicatedCounts, features.FeatureSet, dataset.AgePanel]:
    """Panel, features and the core's dataset for one design, in one step."""
    built = dataset.build_panel(read, design=design, districts=districts, level=level,
                                min_total=min_total)
    feature_set = features.build(built, wanted=wanted)
    data = built.build(covariates=feature_set.covariates, hypotheses=feature_set.hypotheses,
                       strata=feature_set.strata,
                       provenance={"use_case": "uc5_einwohner", "design": design,
                                   "stichtag": sources.reference_date(read.period),
                                   "nachbarschaft": built.report.level})
    return data, feature_set, built


# --- the ablation this use case is about -------------------------------------------------------

LEVEL_HEADER = ("ebene", "bezeichnung", "einheiten", "bezirke", "einwohner", "hypothese",
                "verdict", "ampel", "vorhersagegewinn", "p", "trennschaerfe", "grund")


@dataclass(frozen=True)
class LevelStep:
    """One level of the hierarchy: the same analysis with a wider or narrower neighbourhood."""
    level: int
    label: str
    units: int
    districts: int
    residents: int
    verdicts: Mapping[str, Verdict]

    def as_rows(self) -> list[list[object]]:
        from berlinlib import verdicts as lights
        rows = []
        for name, verdict in sorted(self.verdicts.items()):
            light = lights.light(verdict)
            evidence = verdict.evidence
            rows.append([self.level, self.label, self.units, self.districts, self.residents,
                         name, verdict.label, light.label, evidence.get("g_rw", ""),
                         evidence.get("p", ""), evidence.get("power", ""),
                         lights.reason_text(verdict.reason)])
        return rows


def neighbourhood_curve(read: sources.Reading, names: Sequence[str], *,
                        levels: Sequence[int] = tuple(dataset.LEVELS),
                        design: str = dataset.RAEUME,
                        districts: Sequence[str] | None = None,
                        settings: Mapping[str, object] | None = None,
                        on_step: object = None) -> list[LevelStep]:
    """The same analysis with the neighbourhood read at one hierarchy level after another.

    Only the definition of "neighbour" changes between the steps; the counts, the units and the
    baseline stay the same. How far up the hierarchy a finding survives is therefore a measured
    statement about the reach of the resemblance, not about the amount of data.
    """
    merged = {**DEFAULTS, **dict(settings or {})}
    if design == dataset.REGIONEN:
        merged = {**merged, "evidence": "REPLICATES"}
    out = []
    for level in levels:
        try:
            dataset.parent_level_for(design, level)
        except DataProblem:        # a level that is not above this design's unit is skipped
            continue
        data, feature_set, built = prepare(read, design=design, districts=districts, level=level,
                                           min_total=int(merged["min_total"]), wanted=names)
        if not built.unit_ids or not feature_set.hypotheses:
            continue
        result = analyse(data, list(feature_set.hypotheses),
                         baseline_for=feature_set.baseline_for, settings=merged)
        step = LevelStep(level=level, label=dataset.LEVELS[level],
                         units=built.report.units, districts=built.report.districts_used,
                         residents=built.report.residents, verdicts=dict(result.verdicts))
        out.append(step)
        if on_step is not None:
            on_step(step)                                 # type: ignore[operator]
    return out
