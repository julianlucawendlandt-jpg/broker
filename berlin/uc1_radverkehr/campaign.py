"""How much counting it takes: the campaign plan.

This is what use case 1 is for. Everything before it establishes that a hypothesis *can* be
tested on Berlin's counting data and measures how noisy repeated weeks are; this module turns
that into the answer a transport planner needs before buying anything:

> To see a change of this size in the hourly profile with 80 % certainty, you need **N counting
> locations over W weeks**, and that costs **C euro**.

Two independent routes to it, both from the core
------------------------------------------------
- **Measured (`depth_curve`).** Thin the real counts to a fraction of their depth and run the
  whole analysis again. The fraction at which the verdict stops being "nachweisbar" is the
  counting effort the answer actually needs -- no model of the noise is involved, because the
  noise is the data's own.
- **Forecast (`plan`, `frontier`).** `core.prospective` computes the signal per count once and
  then answers every "what if" by arithmetic: the smallest detectable effect, the power at any
  depth, whether depth alone can ever reach the target, and how many units are needed. That is
  what makes a whole cost frontier affordable to compute.

The two axes of a counting campaign
-----------------------------------
The core's planning model has one axis that raises power -- the number of *units* -- and one
that raises the depth of each unit. A counting campaign has exactly the same two:

| campaign                      | core                 |
| ----------------------------- | -------------------- |
| more counting locations       | more units           |
| counting for longer per site  | depth multiplier `m` |
| repeating the whole campaign  | replicates `R`       |

The third row is the one worth saying out loud: repeating a campaign costs money and does
**not** raise the power of this test (the core's design rule D-7). What raises it is counting
at more places, or counting longer. A plan that says so is more useful than one that quietly
charges for replicates.

Folds and K
-----------
The forecast depends on the number of held-out blocks K. The analysis holds stations out in
`n_folds` blocks, so the planning template is re-grouped into exactly those blocks
(`planning_template`) before the forecast is computed. Without that step the plan would silently
use one block per station and report a different power than the analysis measured.
"""
from __future__ import annotations

import dataclasses
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np

from berlinlib import numbers_de
from berlinlib.timeaxis import HOURS_OF_WEEK
from core import folds, models, prospective, resolution, thinning
from core.models import FitCache
from core.types import Design, PlanResult, PlanSpec, ReplicatedCounts

from . import analysis, features

#: Hours of counting one unit of the WEATHER design represents.
HOURS_PER_UNIT = HOURS_OF_WEEK


@dataclass(frozen=True)
class CampaignPrices:
    """What a counting campaign costs, in the units a planner budgets in.

    `per_site` is what it costs to equip and install one counting location at all; `per_week`
    what one further week of counting at one location costs. The core prices a design as
    `R x (per_library + m x per_million_reads x base_reads / 1e6)`, so with `base_reads` (the
    mean counts per site at the reference duration) and `weeks_at_reference` these map exactly
    onto the core's two price keys -- see `core_prices`.
    """
    per_site: float = 1200.0
    per_week: float = 150.0
    weeks_at_reference: float = 1.0
    currency: str = "EUR"

    def core_prices(self, base_reads: float) -> dict[str, float]:
        """The core's price table that reproduces this campaign's cost exactly.

        `m x per_million_reads x base_reads / 1e6` has to equal `m x weeks_at_reference x
        per_week`, which fixes `per_million_reads`.
        """
        if base_reads <= 0:
            raise ValueError("base_reads must be positive to price a campaign")
        per_million = self.weeks_at_reference * self.per_week * 1e6 / base_reads
        return {"per_library": self.per_site, "per_million_reads": per_million}

    def cost(self, sites: float, weeks: float) -> float:
        """What `sites` locations counting for `weeks` weeks each cost."""
        return sites * (self.per_site + weeks * self.per_week)


# --- the template the forecast is computed on -------------------------------------------------

def planning_template(dataset: ReplicatedCounts, n_folds: int, seed: int = 0) -> ReplicatedCounts:
    """`dataset` with its units re-grouped into exactly `n_folds` held-out blocks.

    The groups of the analysis are the counting stations; the analysis holds them out in
    `n_folds` blocks. The forecast counts groups, so the template has to carry the blocks, not
    the stations, or the plan and the analysis would disagree about K.
    """
    assignment = folds.assign(folds.group_totals(dataset), n_folds)
    width = len(str(max(assignment.n_folds - 1, 1)))
    units = tuple(dataclasses.replace(u, group=f"block{assignment.fold_of[u.group]:0{width}d}")
                  for u in dataset.units)
    return dataset.with_counts(dataset.counts, units=units)


def baseline_fit(dataset: ReplicatedCounts, covariates: Sequence[str], prior_sd: float) -> object:
    """The baseline fitted on every unit, which the forecast's information matrix needs."""
    model = models.GLM(tuple(covariates), [], prior_sd)
    return resolution.pooled_baseline(dataset, model, FitCache())


def reference_depths(dataset: ReplicatedCounts) -> np.ndarray:
    """Counts per unit and replicate at the reference duration, in unit order."""
    replicates = dataset.independent
    return np.array([float(np.mean([dataset.counts[(r, "main")][k].sum() for r in replicates]))
                     for k in range(len(dataset.units))])


# --- the forecast -------------------------------------------------------------------------

@dataclass(frozen=True)
class Forecast:
    """The forecast of one hypothesis on one dataset, in campaign terms."""
    hypothesis: str
    effect: float
    beta: float
    n_folds: int
    columns: int                       # d: how many coefficients the hypothesis adds
    units: int                         # station-weeks the forecast starts from
    counts_per_unit: float             # mean bicycles per station-week
    signal_per_count: float            # s at effect = 1
    power: float                       # power at the reference campaign
    mde: float | None                  # smallest detectable effect, None if beyond the search
    saturated_power: float             # power if each site counted for ever
    depth_can_reach_target: bool
    required_units: int | None         # station-weeks needed at the reference duration

    def as_dict(self) -> dict:
        return {"hypothese": self.hypothesis, "effekt": self.effect, "beta": self.beta,
                "bloecke_k": self.n_folds, "spalten_d": self.columns,
                "einheiten": self.units, "zaehlungen_je_einheit": self.counts_per_unit,
                "signal_je_zaehlung": self.signal_per_count, "trennschaerfe": self.power,
                "kleinster_nachweisbarer_effekt": self.mde,
                "trennschaerfe_bei_unendlicher_tiefe": self.saturated_power,
                "tiefe_erreicht_ziel": self.depth_can_reach_target,
                "benoetigte_einheiten": self.required_units}


def forecast(dataset: ReplicatedCounts, hypothesis: str, *, beta: float, effect: float,
             covariates: Sequence[str], n_folds: int, alpha: float = 0.05,
             power_target: float = 0.8, prior_sd: float = 1.0) -> Forecast:
    """The campaign forecast of one hypothesis, from `core.prospective`'s own functions."""
    template = planning_template(dataset, n_folds)
    base = baseline_fit(template, covariates, prior_sd)
    ids = [u.id for u in template.units]
    depths = {u: d for u, d in zip(ids, reference_depths(template), strict=True)}
    plant = {hypothesis: np.array([1.0])}
    s_unit = prospective.signal_per_read(template, base, (hypothesis,), plant, depths)
    t = np.array([depths[u] for u in ids])
    d = template.feature(hypothesis).n_columns
    k = len({u.group for u in template.units})
    s = effect * effect * s_unit
    factor = prospective.required_units(s, t, beta, d, k, alpha, power_target)
    saturated = prospective.saturated_power(s, t, beta, d, k, alpha)
    return Forecast(
        hypothesis=hypothesis, effect=effect, beta=beta, n_folds=k, columns=d, units=len(ids),
        counts_per_unit=float(t.mean()),
        signal_per_count=s_unit,
        power=prospective.power_of(s, t, beta, d, k, alpha),
        mde=prospective.minimum_detectable_effect(s_unit, t, beta, d, k, alpha, power_target),
        saturated_power=saturated,
        depth_can_reach_target=saturated >= power_target,
        required_units=None if factor is None else math.ceil(factor * len(t)))


def core_plan(dataset: ReplicatedCounts, hypothesis: str, *, beta: float, effect: float,
              covariates: Sequence[str], n_folds: int, prices: CampaignPrices,
              coverage_grid: Sequence[float] = (0.25, 0.5, 1.0),
              repetitions_grid: Sequence[int] = (2, 3, 4),
              alpha: float = 0.05, power_target: float = 0.8, prior_sd: float = 1.0,
              seed: int = 0) -> PlanResult:
    """`core.prospective.plan` on the real counting data, with the core's own two design axes.

    The returned `PlanResult` is the core's, unmodified. Its axes read as follows here:

    - the depth multiplier `m` is the **share of the week actually counted** -- 0.5 means a
      sensor that records every other day, or twelve hours a day instead of twenty-four. This
      is the axis `depth_curve` measures directly on the real counts.
    - the replicate count `R` is **repetitions of the whole campaign**. The plan prices them and
      states, as the core always does, that they do not raise this test's power.

    The axis a planner usually asks about first -- more counting locations -- is the number of
    *units*, which the core reports as `required_units`; `frontier` prices it.
    """
    template = planning_template(dataset, n_folds)
    base = baseline_fit(template, covariates, prior_sd)
    base_reads = float(reference_depths(template).sum())
    spec = PlanSpec(
        effect=effect, alpha=alpha, power_target=power_target,
        design_space={"replicates": tuple(int(r) for r in repetitions_grid),
                      "depth_multipliers": tuple(float(c) for c in coverage_grid)},
        prices=prices.core_prices(base_reads), n_sim=0, seed=seed)
    return prospective.plan(
        template=template, base=base, components=(hypothesis,),
        unit_plant={hypothesis: np.array([1.0])}, beta=beta, spec=spec,
        reference=Design(R=max(template.n_independent, 2), m=1.0), base_reads=base_reads,
        provenance={"dataset": dataset.content_hash, "spec": spec.content_hash,
                    "hypothesis": hypothesis},
        assumptions={"beta": beta, "effect": effect, "n_folds": n_folds,
                     "counts_per_unit": float(reference_depths(template).mean()),
                     "replicates_affect_power": False})


# --- the campaign frontier ------------------------------------------------------------------

@dataclass(frozen=True)
class CampaignDesign:
    """One candidate campaign and what it buys."""
    sites: int
    weeks: float
    unit_count: float                  # station-weeks of data it produces
    counts_total: float                # bicycles it is expected to count
    power: float
    mde: float | None                  # smallest effect this campaign could still detect
    cost: float
    reaches_target: bool

    def as_row(self) -> list:
        return [self.sites, self.weeks, self.unit_count, self.counts_total, self.power,
                self.mde, self.cost, self.reaches_target]

    def describe(self, currency: str = "EUR") -> str:
        weeks = "1 Woche" if self.weeks == 1 else f"{self.weeks:g} Wochen"
        money = numbers_de.thousands(self.cost)
        smallest = "kein Effekt im Suchbereich" if self.mde is None else f"ab {self.mde:.3f}"
        return (f"{self.sites} Zählstellen über {weeks}: Trennschärfe {self.power:.2f}, "
                f"nachweisbar {smallest}, {money} {currency}")


FRONTIER_HEADER = ("zaehlstellen", "wochen", "einheiten", "zaehlungen", "trennschaerfe",
                   "kleinster_nachweisbarer_effekt", "kosten", "ziel_erreicht")


@dataclass
class Frontier:
    """Every priced campaign, and the cheapest one that reaches the target."""
    designs: list = field(default_factory=list)
    chosen: CampaignDesign | None = None
    prices: CampaignPrices = field(default_factory=CampaignPrices)
    target: float = 0.8

    def rows(self) -> list[list]:
        return [d.as_row() for d in self.designs]

    def summary(self) -> str:
        if self.chosen is None:
            best = max(self.designs, key=lambda d: d.power) if self.designs else None
            if best is None:
                return "Keine Kampagne bewertet."
            weeks = "1 Woche" if best.weeks == 1 else f"{best.weeks:g} Wochen"
            return (f"Kein Entwurf im Raster erreicht die Trennschärfe {self.target:.0%}; "
                    f"am weitesten kommen {best.sites} Zählstellen über {weeks} "
                    f"mit {best.power:.2f}.")
        d = self.chosen
        weeks = "1 Woche" if d.weeks == 1 else f"{d.weeks:g} Wochen"
        money = numbers_de.thousands(d.cost)
        return (f"{d.sites} Zählstellen über {weeks} erreichen die Trennschärfe "
                f"{self.target:.0%} (erreicht {d.power:.2f}) und kosten "
                f"{money} {self.prices.currency}.")


def design_mde(s_unit: float, t: np.ndarray, beta: float, d: int, k: int, alpha: float,
               target: float, unit_factor: float, m: float = 1.0,
               largest: float = prospective.MDE_MAX) -> float | None:
    """The smallest effect a campaign of `unit_factor` times the template's units can detect.

    `core.prospective.minimum_detectable_effect` answers this for the depth axis but has no
    units axis, so the same bisection is done here on `core.prospective.power_of`, which does.
    The signal is quadratic in the effect (`s = delta^2 s_unit`) and the power rises with the
    signal, so the bisection is sound; None means even `largest` does not reach the target.
    """
    if s_unit <= 0:
        return None

    def reaches(delta: float) -> bool:
        return prospective.power_of(delta * delta * s_unit, t, beta, d, k, alpha, m=m,
                                    units=unit_factor) >= target

    if not reaches(largest):
        return None
    low, high = 0.0, largest
    for _ in range(200):
        if high - low <= 1e-10 * high:
            break
        middle = 0.5 * (low + high)
        low, high = (low, middle) if reaches(middle) else (middle, high)
    return high


def frontier(dataset: ReplicatedCounts, hypothesis: str, *, beta: float, effect: float,
             covariates: Sequence[str], n_folds: int, prices: CampaignPrices,
             sites_grid: Sequence[int] = (3, 4, 6, 8, 12, 16, 24, 32, 48),
             weeks_grid: Sequence[float] = (1, 2, 4, 8, 13, 26),
             alpha: float = 0.05, power_target: float = 0.8,
             prior_sd: float = 1.0) -> Frontier:
    """The power and the cost of every (locations x weeks) campaign in the grid.

    Power comes from `core.prospective.power_of`: `weeks` multiplies each unit's depth and
    `sites` multiplies the number of units, both relative to the campaign the data already
    represent. The cheapest design reaching `power_target` is `chosen` (ties: fewer locations,
    then fewer weeks).
    """
    template = planning_template(dataset, n_folds)
    base = baseline_fit(template, covariates, prior_sd)
    ids = [u.id for u in template.units]
    t = reference_depths(template)
    depths = dict(zip(ids, t, strict=True))
    plant = {hypothesis: np.array([1.0])}
    s_unit = prospective.signal_per_read(template, base, (hypothesis,), plant, depths)
    s = effect * effect * s_unit
    d = template.feature(hypothesis).n_columns
    k = len({u.group for u in template.units})

    out = Frontier(prices=prices, target=power_target)
    for sites in sorted({int(x) for x in sites_grid if int(x) >= k}):
        for weeks in sorted({float(w) for w in weeks_grid}):
            unit_factor = (sites * weeks) / max(len(ids), 1)
            power = prospective.power_of(s, t, beta, d, k, alpha, m=1.0, units=unit_factor)
            out.designs.append(CampaignDesign(
                sites=sites, weeks=weeks, unit_count=float(sites * weeks),
                counts_total=float(t.mean() * sites * weeks), power=power,
                mde=design_mde(s_unit, t, beta, d, k, alpha, power_target, unit_factor),
                cost=prices.cost(sites, weeks),
                reaches_target=power >= power_target))
    feasible = [x for x in out.designs if x.reaches_target]
    if feasible:
        out.chosen = min(feasible, key=lambda x: (x.cost, x.sites, x.weeks))
    out.designs.sort(key=lambda x: (x.cost, x.sites, x.weeks))
    return out


def reference_note(dataset: ReplicatedCounts) -> str:
    """One sentence saying what campaign the data themselves already are."""
    sites = len({u.id.split("/")[0] for u in dataset.units}) or 1
    weeks = len(dataset.units) / sites
    return (f"Die Daten selbst entsprechen {sites} Zählstellen über im Mittel {weeks:.1f} Wochen "
            f"({len(dataset.units)} Einheiten).")


# --- the measured route: thinning --------------------------------------------------------

@dataclass(frozen=True)
class DepthStep:
    """The analysis re-run at one depth fraction."""
    fraction: float
    counts: int
    verdicts: Mapping[str, str]
    p_values: Mapping[str, float | None]
    powers: Mapping[str, float | None]

    def as_rows(self) -> list[list]:
        return [[self.fraction, self.counts, name, self.verdicts[name],
                 self.p_values.get(name), self.powers.get(name)]
                for name in sorted(self.verdicts)]


DEPTH_HEADER = ("tiefenanteil", "zaehlungen", "hypothese", "verdict", "p", "trennschaerfe")


def depth_curve(dataset: ReplicatedCounts, names: Sequence[str], *,
                fractions: Sequence[float] = (1.0, 0.5, 0.25, 0.1),
                settings: Mapping[str, object] | None = None,
                seed: int = 20261215) -> list[DepthStep]:
    """Run the whole analysis again at each depth fraction of the real counts.

    The fractions are nested subsamples (`core.thinning.thin_nested`), so a shallower campaign
    is literally a subset of a deeper one -- the curve is a curve, not a set of unrelated runs.
    Counting half as long is a fair picture of thinning to 0.5 as long as a station's hourly
    profile does not change over the campaign, which is the assumption to state.
    """
    steps = []
    for fraction, thinned in zip(fractions, thinning.thin_nested(dataset, list(fractions), seed),
                                 strict=True):
        result = analysis.analyse(thinned, names, settings=settings)
        counts = int(sum(int(y.sum()) for r in thinned.independent
                         for y in thinned.counts[(r, "main")]))
        steps.append(DepthStep(
            fraction=float(fraction), counts=counts,
            verdicts={n: v.label for n, v in result.verdicts.items()},
            p_values={n: v.evidence.get("p_adjusted", v.evidence.get("p"))
                      for n, v in result.verdicts.items()},
            powers={n: v.evidence.get("power") for n, v in result.verdicts.items()}))
    return steps


def default_covariates() -> tuple[str, str]:
    return (features.HOUR, features.WEEKDAY)
