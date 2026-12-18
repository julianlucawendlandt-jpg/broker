"""Running the recoverability core on the accident hours.

Why the analysis runs in *passes*
---------------------------------
One `AnalysisSpec` carries one null **and one baseline**. The hypotheses here need both: the
clock-defined night is exchanged between the hours inside one district-month (`POSITIONS`), the
seasonal darkness between whole district-months (`UNITS`), and `polizei_dunkelheit` has to beat the
computed darkness, so it carries a baseline of its own (`features.FeatureSet.baseline_for`). The
passes are therefore grouped by null, stratum and baseline; Holm's correction applies inside a
pass, over the hypotheses that share all three.

What the core is asked for
--------------------------
With one independent replicate per district-month the evidence comes from held-out **districts**
(`evidence = GROUPS`). The read-depth forecast (T6) and the design task (T11) are then
`NOT_APPLICABLE` and the resolution sweep (T8) has no replicate pair -- which is why
`dataset.JAHRE` exists: there the published years are repeated measurements of the same monthly
profile.

The ablation this use case is about
-----------------------------------
`group_curve` runs the same analysis for one group of road users after another (bicycles,
pedestrians, motorbikes, the severe ones, all of them). Each group is counted against the
accidents that are *not* in it, so the curve answers one question five times over: for whom does
darkness predict the hour beyond the traffic that was there anyway?
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from core import planner
from core.types import AnalysisSpec, Dispersion, ReplicatedCounts, ResolutionResult, Verdict

from . import dataset, features, sources

#: Defaults chosen so that one run is honest first and quick second.
DEFAULTS = {
    "evidence": "GROUPS",    # held-out districts; "REPLICATES" where years are repetitions
    "baseline": (features.DAY_PART, features.COMPARISON),
    "alpha": 0.05,
    "power_target": 0.8,
    "delta_star": 0.25,      # a log-ratio of 0.25 between a dark and a light hour
    "n_folds": 4,
    "n_perm": 199,
    "n_boot": 200,
    "n_sim": 20,
    "min_total": dataset.MIN_TOTAL,
    "prior_sd": 1.0,
    "bin_widths": (1, 2, 3, 4, 6),      # hour grids the resolution sweep compares
    "agreement_threshold": 0.5,
    "seed": 20261215,
}

QUICK = {**DEFAULTS, "n_perm": 59, "n_sim": 10, "n_boot": 100}


@dataclass(frozen=True)
class Pass:
    """One run of the core: a null, its stratum, its baseline and the hypotheses it tests."""
    null: str
    strata: str | None
    baseline: tuple
    hypotheses: tuple

    @property
    def name(self) -> str:
        return f"{self.null}/{self.strata or 'ohne Schichten'}/{'+'.join(self.baseline)}"


def passes(names: Sequence[str], baseline_for: Mapping[str, Sequence[str]] | None = None,
           settings: Mapping[str, object] | None = None) -> list[Pass]:
    """The hypotheses grouped by null, stratum and baseline, in a stable order."""
    base = tuple((settings or {}).get("baseline", DEFAULTS["baseline"]))   # type: ignore[arg-type]
    if not names:
        return [Pass(null="POSITIONS", strata=None, baseline=base, hypotheses=())]
    grouped: dict[tuple[str, str | None, tuple], list[str]] = {}
    for name in names:
        null, stratum = features.NULL_FOR.get(name, ("UNITS", None))
        baseline = tuple((baseline_for or {}).get(name, base))
        grouped.setdefault((null, stratum, baseline), []).append(name)
    return [Pass(null=null, strata=stratum, baseline=baseline, hypotheses=tuple(members))
            for (null, stratum, baseline), members in sorted(
                grouped.items(), key=lambda item: (item[0][0], item[0][1] or "", item[0][2]))]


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
        return {f"pass_{step.name}": {"spec": spec.content_hash,
                                      "dataset": result.provenance["dataset"],
                                      "core_version": result.provenance["core_version"]}
                for step, spec, result in self.results}


def analyse(data: ReplicatedCounts, names: Sequence[str], *,
            baseline_for: Mapping[str, Sequence[str]] | None = None,
            settings: Mapping[str, object] | None = None,
            on_event: object = None) -> AnalysisResult:
    """Run one pass per null-and-baseline and collect the verdicts."""
    merged = {**DEFAULTS, **dict(settings or {})}
    out = AnalysisResult(settings=dict(merged))
    out.leverages = features.leverages(dict(data.hypotheses), dict(data.strata), names)
    for step in passes(names, baseline_for, merged):
        spec = spec_for(step, merged)
        result = planner.run(data, spec, on_event)      # type: ignore[arg-type]
        out.results.append((step, spec, result))
        for name in step.hypotheses:
            outcome = result.outcomes.get(("T10", name))
            if outcome is not None and outcome.status == "RAN":
                out.verdicts[name] = outcome.value
    return out


# --- building one dataset ---------------------------------------------------------------------

def prepare(read: sources.Reading, *, design: str = dataset.MONATE,
            outcome: str = sources.DEFAULT_GROUP, years: Sequence[int] | None = None,
            districts: Sequence[str] | None = None, min_total: int = dataset.MIN_TOTAL,
            wanted: Sequence[str] = features.ALL_HYPOTHESES) -> tuple:
    """(core dataset, feature set, panel) of one design and one group of accidents."""
    built = dataset.build_panel(read, design=design, outcome=outcome, years=years,
                                districts=districts, min_total=min_total)
    feature_set = features.build(built.unit_ids, built.comparison, built.recorded_darkness,
                                 wanted=wanted, with_comparison=outcome != sources.WHOLE)
    data = built.build(covariates=feature_set.covariates,
                       hypotheses=feature_set.hypotheses,
                       provenance={"use_case": "uc4_unfaelle", "design": design,
                                   "outcome": outcome,
                                   "years": list(built.report.years)})
    return data, feature_set, built


# --- the ablation this use case is about -------------------------------------------------------

GROUP_HEADER = ("gruppe", "bezeichnung", "gezaehlt", "vergleichsgruppe", "anteil_gruppe",
                "einheiten", "bezirke", "hypothese", "verdict", "ampel", "vorhersagegewinn",
                "p", "trennschaerfe", "grund")

#: The groups the curve compares, in the order a report lists them.
CURVE_GROUPS = ("rad", "fuss", "krad", "schwer", "alle")


@dataclass(frozen=True)
class GroupStep:
    """One group of road users, counted against the accidents it does not belong to."""
    group: str
    label: str
    counted: int
    comparison: int
    share: float
    units: int
    districts: int
    verdicts: Mapping[str, Verdict]
    dropped: Mapping[str, str] = field(default_factory=dict)

    def as_rows(self) -> list[list[object]]:
        """One row per hypothesis, including the ones this group could not build.

        A hypothesis that is missing from a group is a finding, not an omission: `alle` has no
        comparison group, so `polizei_dunkelheit` cannot be tested there. It is written as
        `NOT_EVALUATED` with the reason, so the table has the same hypotheses in every group.
        """
        from berlinlib import verdicts as lights
        rows = []
        for name, verdict in sorted(self.verdicts.items()):
            light = lights.light(verdict)
            evidence = verdict.evidence
            rows.append([self.group, self.label, self.counted, self.comparison, self.share,
                         self.units, self.districts, name, verdict.label, light.label,
                         evidence.get("g_rw", ""), evidence.get("p", ""),
                         evidence.get("power", ""), lights.reason_text(verdict.reason)])
        for name, why in sorted(self.dropped.items()):
            if name in self.verdicts:
                continue
            light = lights.LIGHTS["NOT_EVALUATED"]
            rows.append([self.group, self.label, self.counted, self.comparison, self.share,
                         self.units, self.districts, name, "NOT_EVALUATED", light.label,
                         "", "", "", why])
        return rows


def group_curve(read: sources.Reading, names: Sequence[str], *,
                groups: Sequence[str] = CURVE_GROUPS, design: str = dataset.MONATE,
                years: Sequence[int] | None = None, districts: Sequence[str] | None = None,
                settings: Mapping[str, object] | None = None,
                on_step: object = None) -> list[GroupStep]:
    """The same analysis for one group of road users after another.

    This is the question the use case exists for. An hour profile of accidents is in the first
    place an hour profile of traffic; only the comparison with the accidents of everybody else at
    the same hour turns it into a statement about who is at risk when. `alle` is part of the curve
    because it is the one group without a comparison -- the question a dashboard asks.
    """
    merged = {**DEFAULTS, **dict(settings or {})}
    if design == dataset.JAHRE:
        merged = {**merged, "evidence": "REPLICATES"}
    out = []
    for group in groups:
        data, feature_set, built = prepare(
            read, design=design, outcome=group, years=years, districts=districts,
            min_total=int(merged["min_total"]), wanted=names)
        if not built.unit_ids or not feature_set.hypotheses:
            continue
        result = analyse(data, list(feature_set.hypotheses),
                         baseline_for=feature_set.baseline_for, settings=merged)
        step = GroupStep(group=group, label=sources.GROUPS[group][0],
                         counted=built.report.counted, comparison=built.report.comparison,
                         share=built.report.share, units=built.report.units,
                         districts=built.report.districts_used,
                         verdicts=dict(result.verdicts),
                         dropped=dict(feature_set.dropped))
        out.append(step)
        if on_step is not None:
            on_step(step)                                 # type: ignore[operator]
    return out
