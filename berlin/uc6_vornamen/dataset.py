"""Part of use case 6: the name lists as a replicated counting panel over the registry offices.

The positional axis is the **registry office**: twelve positions, in the alphabetical order of
`berlinlib.lor.NAMES`. A count is one name-giving. A unit is one name and sex (`Marie/w`), and
its profile over the twelve offices is what the analysis is about.

Two designs, as in the other use cases
--------------------------------------
* `KOHORTE`: a unit is a name in **one** published year, with one independent replicate, grouped
  by the name's first letter (`evidence = GROUPS`). The held-out evidence is held-out letters,
  so a verdict says: on names whose first letter the fit never saw.
* `JAHRGAENGE`: a unit is a name, and each year is a replicate of it. The same twelve profiles
  are then measured several times over, which is where the dispersion between cohorts (T3) and
  the reproducibility of the office axis (T8) come from.

The axis has no order
---------------------
Offices are nominal. Binning neighbouring positions, which is what the resolution sweep does on
a clock or a calendar, would here merge alphabetical neighbours -- Friedrichshain-Kreuzberg with
Lichtenberg -- and mean nothing. The sweep is therefore run at width 1 only, where it answers a
real question: does the same name land in the same offices in the next cohort?

What the four censoring scenarios do
------------------------------------
Cells with at most one child are missing from the published lists (`sources`). `censoring=`
decides what is assumed about them:

* `IGNORIEREN`  -- nothing is added; the analysis reads the file as published (the default).
* `PROPORTIONAL`-- the removed mass of a name is spread over the offices it is missing from, in
  proportion to how many name-givings those offices registered in total.
* `KLEINSTE` / `GROESSTE` -- all of it is put into the single smallest, respectively largest, of
  those offices: the two extremes the suppression allows.

No scenario is the truth. Running all four is the point: a verdict that is the same under all of
them does not depend on the suppression, and one that changes does.

One limitation of the scenarios, stated rather than hidden: the publisher suppresses per *name
position*, while this use case counts across positions (`sources`). A name visible in all twelve
offices at the first position may still have been suppressed at the second. Because a scenario
only places mass in offices the name is missing from *in total*, some mass can end up with no
eligible office at all; it is reported as `unplaceable` instead of being put somewhere.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from berlinlib import lor, numbers_de, panel
from berlinlib.errors import DataProblem
from core.types import ReplicatedCounts

from . import sources

KOHORTE = "KOHORTE"
JAHRGAENGE = "JAHRGAENGE"
DESIGNS = (KOHORTE, JAHRGAENGE)
TOTAL_REPLICATE = "gesamt"

#: The twelve offices, in the order the positional axis uses.
OFFICE_AXIS: tuple[str, ...] = lor.NAMES
OFFICE_INDEX: Mapping[str, int] = {name: i for i, name in enumerate(OFFICE_AXIS)}

#: The readings of the suppressed cells (see the module docstring).
IGNORE = "IGNORIEREN"
PROPORTIONAL = "PROPORTIONAL"
SMALLEST = "KLEINSTE"
LARGEST = "GROESSTE"
SCENARIOS = (IGNORE, PROPORTIONAL, SMALLEST, LARGEST)

#: The fewest visible name-givings a unit must hold to be worth a profile.
MIN_TOTAL = 20


def year_replicate(year: int) -> str:
    return f"jahrgang_{year}"


@dataclass
class BuildReport:
    """What was counted, what was added by a scenario, and what could not be placed."""
    design: str
    censoring: str
    years: tuple = ()
    min_total: int = MIN_TOTAL
    visible: int = 0
    added: int = 0
    unplaceable: int = 0
    names_read: int = 0
    units: int = 0
    letters: int = 0
    account: panel.PanelAccount = field(default_factory=panel.PanelAccount)
    notes: list = field(default_factory=list)

    @property
    def balanced(self) -> bool:
        return self.account.balanced and self.account.offered == self.visible + self.added

    def as_dict(self) -> dict:
        return {"entwurf": self.design, "zensur": self.censoring, "jahre": list(self.years),
                "min_gesamt": self.min_total, "sichtbar_gezaehlt": self.visible,
                "zensurmasse_verteilt": self.added,
                "zensurmasse_nicht_platzierbar": self.unplaceable,
                "namen_gelesen": self.names_read, "einheiten": self.units,
                "anfangsbuchstaben": self.letters, "zuordnung": self.account.as_dict(),
                "hinweise": list(self.notes)}

    def summary(self) -> str:
        added = (f", {numbers_de.thousands(self.added)} aus der Zensurmasse ergänzt"
                 if self.added else "")
        scenario = "" if self.censoring == IGNORE else f" [{self.censoring}]"
        return (f"{self.design} {years_text(self.years)}{scenario}: {self.units} Namen aus "
                f"{self.letters} Anfangsbuchstaben, "
                f"{numbers_de.thousands(self.visible)} Namensnennungen" + added)


@dataclass(frozen=True)
class OfficePanel:
    """The panel of one design, with what it was built from."""
    panel: panel.CountPanel
    cohorts: Mapping[int, sources.Cohort]
    report: BuildReport

    @property
    def unit_ids(self) -> tuple[str, ...]:
        return self.panel.unit_ids

    def build(self, **features: object) -> ReplicatedCounts:
        """The core dataset: `covariates=`, `hypotheses=`, `strata=`, `provenance=`."""
        return self.panel.build(**features)             # type: ignore[arg-type]


def _largest_remainder(mass: int, weights: Sequence[float]) -> list[int]:
    """`mass` split over `weights` as whole numbers, keeping the total exactly."""
    total = float(sum(weights))
    if mass <= 0 or total <= 0:
        return [0] * len(weights)
    exact = [mass * w / total for w in weights]
    whole = [int(x) for x in exact]
    left = mass - sum(whole)
    order = sorted(range(len(weights)), key=lambda i: (exact[i] - whole[i], weights[i]),
                   reverse=True)
    for i in order[:left]:
        whole[i] += 1
    return whole


def censored_profile(cohort: sources.Cohort, name: str, sex: str, scenario: str) -> dict:
    """How one scenario places the removed mass of one name: office -> count added.

    The mass can only sit in offices the name is *missing* from -- an office that reports two or
    more children with the name was not suppressed there. If the name is visible in all twelve,
    the mass has nowhere to go and is reported as unplaceable.
    """
    if scenario == IGNORE:
        return {}
    mass = cohort.censored.get((name, sex), 0)
    if mass <= 0:
        return {}
    visible = cohort.counts_of(name, sex)
    eligible = [office for office in OFFICE_AXIS if visible.get(office, 0) <= 0]
    if not eligible:
        return {}
    if scenario == PROPORTIONAL:
        weights = [float(cohort.per_office.get(office, 0)) for office in eligible]
        if sum(weights) <= 0:
            weights = [1.0] * len(eligible)
        return dict(zip(eligible, _largest_remainder(mass, weights), strict=True))
    if scenario in (SMALLEST, LARGEST):
        pick = (min if scenario == SMALLEST else max)(
            eligible, key=lambda office: (cohort.per_office.get(office, 0), office))
        return {pick: mass}
    raise DataProblem([f"censoring scenario {scenario!r} not in {SCENARIOS}"])


def applied(cohort: sources.Cohort, scenario: str) -> tuple[sources.Cohort, int, int]:
    """`cohort` with the suppressed mass placed by `scenario`: (cohort, added, unplaceable).

    Everything downstream -- the counted profiles and the reference profile the hypotheses are
    built from -- then reads one consistent cohort, so a scenario cannot be applied to the counts
    and forgotten in the features.
    """
    if scenario == IGNORE:
        return cohort, 0, 0
    visible = {key: dict(per) for key, per in cohort.visible.items()}
    added = unplaceable = 0
    for (name, sex), mass in sorted(cohort.censored.items()):
        if mass <= 0:
            continue
        placed = censored_profile(cohort, name, sex, scenario)
        if not placed:
            unplaceable += mass
            continue
        target = visible.setdefault((name, sex), {})
        for office, count in placed.items():
            target[office] = target.get(office, 0) + count
            added += count
    per_office = dict.fromkeys(OFFICE_AXIS, 0)
    for per in visible.values():
        for office, count in per.items():
            per_office[office] = per_office.get(office, 0) + count
    out = sources.Cohort(year=cohort.year, visible=visible, censored={},
                         unique_total=cohort.unique_total, per_office=per_office,
                         positions_counted=cohort.positions_counted,
                         unknown_office=cohort.unknown_office,
                         documentation=cohort.documentation)
    return out, added, unplaceable


def build_panel(read: Mapping[int, sources.Cohort], *, design: str = KOHORTE,
                years: Sequence[int] | None = None, censoring: str = IGNORE,
                min_total: int = MIN_TOTAL,
                names: Iterable[str] | None = None) -> OfficePanel:
    """The panel of one design, from cohorts already read.

    `years` selects the cohorts to count (default: every one given; the `KOHORTE` design uses the
    last of them). `censoring` is the reading of the suppressed cells, `min_total` the fewest
    name-givings a unit must hold, `names` an optional restriction to certain `name/sex` units.

    `OfficePanel.cohorts` holds the cohorts **as the scenario reads them**, which is what the
    features must be built from.
    """
    if design not in DESIGNS:
        raise DataProblem([f"design {design!r} not in {DESIGNS}"])
    if censoring not in SCENARIOS:
        raise DataProblem([f"censoring scenario {censoring!r} not in {SCENARIOS}"])
    chosen = tuple(sorted(int(y) for y in (years if years is not None else read)))
    unknown = [y for y in chosen if y not in read]
    if unknown:
        raise DataProblem([f"the cohort of {y} was not read" for y in unknown])
    if not chosen:
        raise DataProblem(["no year to build from"])
    if design == KOHORTE:
        chosen = (chosen[-1],)
    elif len(chosen) < 2:
        raise DataProblem([("the JAHRGAENGE design needs at least two cohorts, so that the same "
                            "name is counted twice")])
    wanted = set(names) if names is not None else None

    report = BuildReport(design=design, censoring=censoring, years=chosen, min_total=min_total)
    replicates = (panel.independent([TOTAL_REPLICATE]) if design == KOHORTE
                  else panel.independent([year_replicate(y) for y in chosen]))
    board = panel.CountPanel(length=len(OFFICE_AXIS), replicates=replicates)
    used: dict[int, sources.Cohort] = {}

    for year in chosen:
        cohort, _added, unplaceable = applied(read[year], censoring)
        used[year] = cohort
        report.unplaceable += unplaceable
        replicate = TOTAL_REPLICATE if design == KOHORTE else year_replicate(year)
        for (name, sex), per_office in sorted(cohort.visible.items()):
            unit = sources.unit_id(name, sex)
            if wanted is not None and unit not in wanted:
                continue
            report.names_read += 1
            board.declare(unit, sources.initial(unit))
            profile = [0] * len(OFFICE_AXIS)
            for office, count in per_office.items():
                index = OFFICE_INDEX.get(office)
                if index is not None:
                    profile[index] += int(count)
            board.add_profile(unit, replicate, profile)
            published = read[year].total_of(name, sex)
            report.visible += published
            report.added += sum(profile) - published

    keep = (board.complete_units(min_total) if design == JAHRGAENGE
            else board.filled_units(min_total))
    board = board.keep(keep)
    report.units = len(keep)
    report.letters = len({board.group_of(u) for u in board.unit_ids})
    report.account = board.account
    report.notes.append(
        "Bezirk ist das Standesamt der Beurkundung, also faktisch der Bezirk der Geburtsklinik, "
        "nicht der Wohnort der Familie")
    if any(read[y].positions_counted for y in chosen):
        report.notes.append(
            "Gezählt werden Namensnennungen, nicht Kinder: ab 2017 zählt die Datei jede "
            "Namensstelle, ein Kind mit drei Vornamen also dreimal")
    report.notes.append(_censoring_note(report, read, chosen))
    if design == JAHRGAENGE:
        report.notes.append(
            f"Einheiten sind Name und Geschlecht; jeder Jahrgang ({years_text(chosen)}) ist eine "
            "Wiederholung desselben Namens, deshalb trägt keine Einheit ein Jahresmerkmal")
    return OfficePanel(panel=board, cohorts=used, report=report)


def years_text(years: Sequence[int]) -> str:
    return "/".join(str(y) for y in years)


def _censoring_note(report: BuildReport, read: Mapping[int, sources.Cohort],
                    years: Sequence[int]) -> str:
    hidden = sum(read[y].censored_total + read[y].unique_total for y in years)
    total = sum(read[y].total for y in years) or 1
    share = hidden / total
    if report.censoring == IGNORE:
        return (f"Gelesen wie veröffentlicht: die {numbers_de.thousands(hidden)} "
                f"Namensnennungen aus Zellen mit höchstens einem Kind ({share:.1%} aller "
                "Nennungen) bleiben unberücksichtigt")
    return (f"Szenario {report.censoring}: {numbers_de.thousands(report.added)} der entfernten "
            "Namensnennungen wurden auf die Standesämter verteilt, aus denen der Name fehlt")
