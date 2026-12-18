"""Running the recoverability core on the first-name profiles.

Why the analysis runs in *passes*
---------------------------------
One `AnalysisSpec` carries one null **and one baseline**. Here all three hypotheses share the
`UNITS` null, but `selten_x_vorjahresprofil` has to beat the past profile itself, not only the
office sizes (`features.BASELINE_FOR`). The passes are therefore grouped by null, stratum *and*
baseline; Holm's correction applies inside a pass, over the hypotheses that share all three.

What the core is asked for
--------------------------
With one independent replicate per cohort the evidence comes from held-out **first letters**
(`evidence = GROUPS`): a verdict then holds for names the fit never saw. The read-depth forecast
(T6) and the design task (T11) are `NOT_APPLICABLE` there, and the resolution sweep (T8) has no
replicate pair -- which is why `dataset.JAHRGAENGE` exists, where every cohort is a repetition of
the same name.

The ablation this use case is about
-----------------------------------
`censoring_curve` runs the whole analysis under the four readings of the suppressed cells
(`dataset.SCENARIOS`). The suppression is not a footnote that can be acknowledged and then
ignored: it is 43 % of all name-givings, and the four scenarios bracket what it can do to a
verdict.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from core import planner
from core.types import AnalysisSpec, Dispersion, ReplicatedCounts, ResolutionResult, Verdict

from . import dataset, features, sources

#: Defaults chosen so that one run is honest first and quick second.
DEFAULTS = {
    "evidence": "GROUPS",    # held-out first letters; "REPLICATES" where cohorts are repetitions
    "baseline": (features.OFFICE_SHARE,),
    "alpha": 0.05,
    "power_target": 0.8,
    "delta_star": 0.25,
    "n_folds": 5,
    "n_perm": 199,
    "n_boot": 200,
    "n_sim": 20,
    "min_total": dataset.MIN_TOTAL,
    "prior_sd": 1.0,
    # The office axis is nominal: binning alphabetical neighbours would mean nothing, so the
    # resolution sweep is run at width 1, where it asks whether a profile repeats at all.
    "bin_widths": (1,),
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


def passes(names: Sequence[str], settings: Mapping[str, object] | None = None) -> list[Pass]:
    """The hypotheses grouped by null, stratum and baseline, in a stable order."""
    base = tuple((settings or {}).get("baseline", DEFAULTS["baseline"]))   # type: ignore[arg-type]
    if not names:
        return [Pass(null="UNITS", strata=None, baseline=base, hypotheses=())]
    grouped: dict[tuple[str, str | None, tuple], list[str]] = {}
    for name in names:
        null, stratum = features.NULL_FOR.get(name, ("UNITS", None))
        baseline = features.BASELINE_FOR.get(name, base)
        grouped.setdefault((null, stratum, tuple(baseline)), []).append(name)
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
            settings: Mapping[str, object] | None = None,
            on_event: object = None) -> AnalysisResult:
    """Run one pass per null-and-baseline and collect the verdicts."""
    merged = {**DEFAULTS, **dict(settings or {})}
    out = AnalysisResult(settings=dict(merged))
    out.leverages = features.leverages(dict(data.hypotheses), dict(data.strata), names)
    for step in passes(names, merged):
        spec = spec_for(step, merged)
        result = planner.run(data, spec, on_event)      # type: ignore[arg-type]
        out.results.append((step, spec, result))
        for name in step.hypotheses:
            outcome = result.outcomes.get(("T10", name))
            if outcome is not None and outcome.status == "RAN":
                out.verdicts[name] = outcome.value
    return out


# --- building one dataset ---------------------------------------------------------------------

def prepare(read: Mapping[int, sources.Cohort], *, design: str = dataset.KOHORTE,
            years: Sequence[int] | None = None, reference_year: int | None = None,
            censoring: str = dataset.IGNORE, min_total: int = dataset.MIN_TOTAL,
            wanted: Sequence[str] = features.ALL_HYPOTHESES) -> tuple:
    """(core dataset, feature set, panel) of one design and one censoring scenario.

    The reference cohort the hypotheses are built from is read under the **same** scenario as the
    counts, and is by default the cohort published before the earliest counted one.
    """
    built = dataset.build_panel(read, design=design, years=years, censoring=censoring,
                                min_total=min_total)
    counted = built.report.years
    year = reference_year if reference_year is not None else min(counted) - 1
    reference = None
    if year in read and year not in counted:
        reference, _added, _unplaceable = dataset.applied(read[year], censoring)
    cohort = built.cohorts[max(counted)]
    feature_set = features.build(cohort, reference, built.unit_ids, wanted=wanted)
    data = built.build(covariates=feature_set.covariates,
                       hypotheses=feature_set.hypotheses,
                       provenance={"use_case": "uc6_vornamen", "design": design,
                                   "censoring": censoring, "years": list(counted),
                                   "reference_year": feature_set.reference_year})
    return data, feature_set, built


# --- the ablation this use case is about -------------------------------------------------------

CENSORING_HEADER = ("szenario", "ergaenzte_nennungen", "nicht_platzierbar", "einheiten",
                    "hypothese", "verdict", "ampel", "vorhersagegewinn", "p", "trennschaerfe")


@dataclass(frozen=True)
class CensoringStep:
    """One reading of the suppressed cells, and what the analysis says under it."""
    scenario: str
    added: int
    unplaceable: int
    units: int
    verdicts: Mapping[str, Verdict]

    def as_rows(self) -> list[list[object]]:
        from berlinlib import verdicts as lights
        rows = []
        for name, verdict in sorted(self.verdicts.items()):
            light = lights.light(verdict)
            evidence = verdict.evidence
            rows.append([self.scenario, self.added, self.unplaceable, self.units, name,
                         verdict.label, light.label, evidence.get("g_rw", ""),
                         evidence.get("p", ""), evidence.get("power", "")])
        return rows


def censoring_curve(read: Mapping[int, sources.Cohort], names: Sequence[str], *,
                    scenarios: Sequence[str] = dataset.SCENARIOS,
                    years: Sequence[int] | None = None, reference_year: int | None = None,
                    settings: Mapping[str, object] | None = None,
                    on_step: object = None) -> list[CensoringStep]:
    """The same analysis under several readings of the suppressed cells.

    A verdict that is the same under all four does not depend on how the suppression is read. One
    that changes between them is a statement about the suppression, not about Berlin -- and since
    nobody outside the registry offices can know which reading is right, that is the end of the
    claim.
    """
    merged = {**DEFAULTS, **dict(settings or {})}
    out = []
    for scenario in scenarios:
        data, feature_set, built = prepare(
            read, design=dataset.KOHORTE, years=years, reference_year=reference_year,
            censoring=scenario, min_total=int(merged["min_total"]), wanted=names)
        if not built.unit_ids or not feature_set.hypotheses:
            continue
        result = analyse(data, list(feature_set.hypotheses), settings=merged)
        step = CensoringStep(scenario=scenario, added=built.report.added,
                             unplaceable=built.report.unplaceable, units=built.report.units,
                             verdicts=dict(result.verdicts))
        out.append(step)
        if on_step is not None:
            on_step(step)                                 # type: ignore[operator]
    return out
