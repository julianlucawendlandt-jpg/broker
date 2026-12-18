"""Running the recoverability core on the counting-station data.

Why the analysis runs in *passes*
---------------------------------
One `AnalysisSpec` carries one null and one stratum, but the hypotheses of this use case need
two different nulls (see `features.NULL_FOR`): rain and public holidays are exchanged between
the days of a week, darkness and school holidays between the weeks of a station. So the core is
run once per null, each pass with the hypotheses that belong to it, and the verdicts are
collected. Holm's multiplicity correction applies inside a pass, over the hypotheses tested
against the same null -- which is the family it is meant for.

What the core is asked for, and what it cannot be asked for here
----------------------------------------------------------------
With one independent replicate the evidence has to come from held-out **stations**
(`evidence = GROUPS`): the model is fitted on some stations and scored on the others. The core
then marks the two tasks that need a second library -- the read-depth forecast (T6) and the
library design (T11) -- as not applicable, and the resolution sweep (T8) as having no replicate
pair. That is not a gap in this use case; it is why `dataset.YEARS` exists, and why `campaign`
takes the dispersion and the resolution from there.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from core import planner
from core.types import AnalysisSpec, Dispersion, ReplicatedCounts, ResolutionResult, Verdict

from . import features

#: Defaults chosen so that one run is honest first and quick second.
#:
#: `n_perm` sets the finest p-value a pass can report (1 / (n_perm + 1)); Holm raises it on its
#: own when the correction needs it (the core's `planner.permutations`). Measured cost per
#: hypothesis on 1 000 station-weeks: about 1.3 s per permutation and 2.8 s per power
#: simulation, so the defaults take roughly five minutes each. `QUICK` trades the finest
#: p-values for a run that finishes in about a minute and a half -- useful while developing,
#: not for a result that gets published.
DEFAULTS = {
    "evidence": "GROUPS",    # held-out stations; "REPLICATES" where years are real repetitions
    "alpha": 0.05,
    "power_target": 0.8,
    "delta_star": 0.25,      # a log-ratio of 0.25 between a flagged and an unflagged hour
    "n_folds": 5,            # held-out stations in five blocks, not one station at a time
    "n_perm": 199,
    "n_boot": 200,
    "n_sim": 20,
    "min_total": 500,        # a station-week with fewer bicycles says little about its shape
    "prior_sd": 1.0,
    "bin_widths": (1, 2, 3, 4, 6),      # hour grids the resolution sweep compares
    "agreement_threshold": 0.5,
    "seed": 20261215,
}


#: A faster, coarser setting: the smallest permutation count that still lets Holm reach alpha
#: for a handful of hypotheses.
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
    """The hypotheses grouped by the null they have to be tested against, in a stable order.

    With no hypothesis at all there is still exactly one pass: the core's global tasks --
    dispersion and resolution -- do not belong to a hypothesis, and measuring them is a reason
    to run on its own (`dataset.YEARS`).
    """
    if not names:
        return [Pass(null="POSITIONS", strata=None, hypotheses=())]
    grouped: dict[tuple[str, str | None], list[str]] = {}
    for name in names:
        key = features.NULL_FOR.get(name, ("POSITIONS", features.HOUR_STRATUM))
        grouped.setdefault(key, []).append(name)
    return [Pass(null=null, strata=stratum, hypotheses=tuple(members))
            for (null, stratum), members in sorted(grouped.items())]


def spec_for(step: Pass, settings: Mapping[str, object]) -> AnalysisSpec:
    """The `AnalysisSpec` of one pass.

    Everything that does not depend on the null is identical in every pass, so two passes
    differ only in what they are meant to differ in.
    """
    return AnalysisSpec(
        hypotheses=step.hypotheses,
        baseline_covariates=(features.HOUR, features.WEEKDAY),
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
    leverages: list = field(default_factory=list)      # features.Leverage
    settings: dict = field(default_factory=dict)

    @property
    def hypotheses(self) -> tuple[str, ...]:
        return tuple(self.verdicts)

    def dispersion(self) -> Dispersion | None:
        """The dispersion the first pass measured (it does not depend on the null)."""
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


def analyse(dataset: ReplicatedCounts, names: Sequence[str], *,
            settings: Mapping[str, object] | None = None,
            on_event: object = None) -> AnalysisResult:
    """Run one pass per null and collect the verdicts.

    `names` are the hypotheses to test; `settings` overrides `DEFAULTS`.
    """
    merged = {**DEFAULTS, **dict(settings or {})}
    out = AnalysisResult(settings=dict(merged))
    out.leverages = features.leverages(dict(dataset.hypotheses), dict(dataset.strata), names)
    for step in passes(names):
        spec = spec_for(step, merged)
        result = planner.run(dataset, spec, on_event)      # type: ignore[arg-type]
        out.results.append((step, spec, result))
        for name in step.hypotheses:
            outcome = result.outcomes.get(("T10", name))
            if outcome is not None and outcome.status == "RAN":
                out.verdicts[name] = outcome.value
    return out


def verdict_of(result: AnalysisResult, name: str) -> Verdict | None:
    return result.verdicts.get(name)
