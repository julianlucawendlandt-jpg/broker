"""The hypotheses of use case 4, as per-hour features, and the null they are tested against.

The hypotheses are the same three the bicycle thefts were tested with (use case 3) -- the share of
the hour that was dark, whether sunrise or sunset falls in it, whether it belongs to the night by
the clock -- plus one this source alone allows: `polizei_dunkelheit`, the share of accidents the
police themselves recorded as having happened in darkness.

Deliberately the same hypotheses, deliberately a different phenomenon. Two counting processes on
the same axis, tested against the same questions, give two different answers, and the comparison
between them is part of the contribution.

The exposure covariate is what makes the question about risk
-----------------------------------------------------------
`vergleichsprofil` is the hour profile of every accident that is *not* in the counted group, as a
log share. It absorbs the plain fact that more accidents happen when more traffic is on the road.
A hypothesis then has to explain where the accidents of *this* group fall beyond that -- which is
as close to "per kilometre travelled" as a dataset without traffic volumes gets.

Why the recorded lighting is tested *after* the computed one
-----------------------------------------------------------
`polizei_dunkelheit` is a recorded field, not a computed one, so it can hold what the sun does not:
street lighting, fog, a low winter sun. Its baseline therefore contains `dunkel_anteil`, and the
verdict answers the narrow question "does the police's own light field add anything the sun does not
already say?". It is built from the **comparison** group's accidents, never from the counted ones,
so it cannot be a function of the counts it predicts.

Why darkness is tested between units and the night within them
-------------------------------------------------------------
As in use case 3: `nachtstunden` is the same array in every unit, so only the `POSITIONS` null can
move it, while `dunkel_anteil` shifts over the year and is therefore exchanged between whole
district-months (`UNITS`). `berlinlib.leverage` measures both before anything is computed.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from statistics import mean

import numpy as np

from berlinlib import panel, solar
from berlinlib.leverage import Leverage, leverage
from berlinlib.timeaxis import HOURS_OF_DAY
from core.types import Feature

#: The baseline covariates.
DAY_PART = "tagesabschnitt"
DAY_PARTS = ("00–05 Uhr", "06–11 Uhr", "12–17 Uhr", "18–23 Uhr")
COMPARISON = "vergleichsprofil"

#: The hypotheses this use case can build.
DARK_SHARE = "dunkel_anteil"            # CONTINUOUS: share of the month's days dark at that hour
TWILIGHT_SHARE = "daemmerung_anteil"    # CONTINUOUS: share of days with sunrise/sunset in it
NIGHT = "nachtstunden"                  # BINARY: 22:00 .. 04:59
POLICE_DARK = "polizei_dunkelheit"      # CONTINUOUS: darkness as the police recorded it

ALL_HYPOTHESES = (DARK_SHARE, TWILIGHT_SHARE, NIGHT, POLICE_DARK)

#: The hours `nachtstunden` covers.
NIGHT_HOURS = (22, 23, 0, 1, 2, 3, 4)

#: Which null each hypothesis is tested against, and within which stratum.
NULL_FOR: Mapping[str, tuple[str, str | None]] = {
    DARK_SHARE: ("UNITS", None),
    TWILIGHT_SHARE: ("UNITS", None),
    POLICE_DARK: ("UNITS", None),
    NIGHT: ("POSITIONS", None),
}

#: Smoothing of the exposure profile: half a count per hour.
_PRIOR = 0.5


@dataclass
class FeatureSet:
    """The features of one build, the units they are defined on, and what was left out."""
    covariates: dict = field(default_factory=dict)
    hypotheses: dict = field(default_factory=dict)
    strata: dict = field(default_factory=dict)
    baseline_for: dict = field(default_factory=dict)
    unit_ids: tuple = ()
    dropped: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(self.hypotheses)

    def as_dict(self) -> dict:
        return {"hypothesen": list(self.hypotheses), "kovariaten": list(self.covariates),
                "schichten": list(self.strata), "einheiten": len(self.unit_ids),
                "baselines": {k: list(v) for k, v in sorted(self.baseline_for.items())},
                "entfallen": dict(self.dropped), "hinweise": list(self.notes)}


def month_of(unit_id: str) -> int:
    """The calendar month of a unit of either design (`Bezirk/2023-07` or `Bezirk/M07`)."""
    tail = unit_id.rsplit("/", 1)[-1]
    digits = tail[-2:]
    if not digits.isdigit():
        raise ValueError(f"unit id {unit_id!r} carries no month")
    return int(digits)


def days_of(month: int, year: int = 2023) -> list[dt.date]:
    """Every day of a calendar month, in a non-leap reference year.

    Darkness is averaged over the days of the month; which year those days come from shifts the
    mean by seconds, so a fixed reference year keeps the feature identical across replicates --
    which is what the `JAHRE` design, whose units carry no year, requires.
    """
    first = dt.date(year, month, 1)
    last = dt.date(year + (month == 12), month % 12 + 1, 1)
    return [first + dt.timedelta(days=offset) for offset in range((last - first).days)]


def day_part_index() -> np.ndarray:
    """The six-hour block of every one of the 24 positions."""
    return np.array([hour // 6 for hour in range(HOURS_OF_DAY)], dtype=np.int64)


def day_part(unit_ids: Sequence[str]) -> Feature:
    blocks = day_part_index()
    return panel.categorical_feature(unit_ids, lambda _u: blocks, levels=len(DAY_PARTS))


def comparison_feature(profiles: Mapping[str, np.ndarray], unit_ids: Sequence[str]) -> Feature:
    """Per hour: the log share of the comparison group's accidents that fell in it."""
    def values(unit: str) -> np.ndarray:
        counts = np.asarray(profiles.get(unit, np.zeros(HOURS_OF_DAY)), dtype=np.float64)
        total = counts.sum()
        share = ((counts + _PRIOR) / (total + _PRIOR * HOURS_OF_DAY) if total > 0
                 else np.full(HOURS_OF_DAY, 1.0 / HOURS_OF_DAY))
        return np.log(share)

    return panel.continuous_feature(unit_ids, values)


def dark_share_feature(unit_ids: Sequence[str]) -> Feature:
    """Per hour: the mean share of that hour that was dark over the month's days."""
    cache = {month: np.array([mean(solar.dark_fraction(day, hour) for day in days_of(month))
                              for hour in range(HOURS_OF_DAY)], dtype=np.float64)
             for month in range(1, 13)}
    return panel.continuous_feature(unit_ids, lambda u: cache[month_of(u)])


def twilight_share_feature(unit_ids: Sequence[str]) -> Feature:
    """Per hour: the share of the month's days whose sunrise or sunset falls inside it."""
    def profile(month: int) -> np.ndarray:
        hits = np.zeros(HOURS_OF_DAY, dtype=np.float64)
        days = days_of(month)
        for day in days:
            rise, set_ = solar.sun_times(day)
            for moment in (rise, set_):
                if moment is not None:
                    hits[moment.hour] += 1
        return hits / max(len(days), 1)

    cache = {month: profile(month) for month in range(1, 13)}
    return panel.continuous_feature(unit_ids, lambda u: cache[month_of(u)])


def night_feature(unit_ids: Sequence[str]) -> Feature:
    """Per hour: whether it belongs to the night, by the clock and not by the sun."""
    flags = np.array([int(hour in NIGHT_HOURS) for hour in range(HOURS_OF_DAY)], dtype=np.int64)
    return panel.binary_feature(unit_ids, lambda _u: flags)


def police_dark_feature(recorded: Mapping[tuple, float], unit_ids: Sequence[str]) -> Feature:
    """Per hour: the share of the comparison group's accidents recorded as darkness."""
    def values(unit: str) -> np.ndarray:
        month = month_of(unit)
        return np.array([recorded.get((month, hour), 0.0) for hour in range(HOURS_OF_DAY)],
                        dtype=np.float64)

    return panel.continuous_feature(unit_ids, values)


# --- can the null actually move this feature? --------------------------------------------------

def leverages(dataset_features: Mapping[str, Feature], strata: Mapping[str, tuple],
              names: Sequence[str]) -> list[Leverage]:
    """The leverage of every named hypothesis under the null it is assigned."""
    out = []
    for name in names:
        null, stratum_name = NULL_FOR.get(name, ("UNITS", None))
        stratum = strata.get(stratum_name) if stratum_name else None
        out.append(leverage(dataset_features[name], stratum, name, null))
    return out


# --- assembling everything ---------------------------------------------------------------------

def build(unit_ids: Sequence[str], comparison: Mapping[str, np.ndarray],
          recorded: Mapping[tuple, float], *, wanted: Sequence[str] = ALL_HYPOTHESES,
          with_comparison: bool = True) -> FeatureSet:
    """Every requested hypothesis on the units given.

    `comparison` are the comparison group's hour profiles per unit and `recorded` its recorded
    darkness per (month, hour); with `with_comparison = False` (the `alle` group, which has no
    comparison) the exposure covariate is left out and `polizei_dunkelheit` cannot be built,
    because it would then be a function of the counted accidents themselves.
    """
    ids = list(unit_ids)
    out = FeatureSet(unit_ids=tuple(ids))
    out.covariates[DAY_PART] = day_part(ids)
    baseline = [DAY_PART]
    if with_comparison:
        out.covariates[COMPARISON] = comparison_feature(comparison, ids)
        baseline.append(COMPARISON)
    else:
        out.notes.append("Ohne Vergleichsgruppe gibt es keine Expositionskovariate: die "
                         "Hypothesen werden nur gegen den Tagesabschnitt geprüft")
    if DARK_SHARE in wanted:
        out.hypotheses[DARK_SHARE] = dark_share_feature(ids)
    if TWILIGHT_SHARE in wanted:
        out.hypotheses[TWILIGHT_SHARE] = twilight_share_feature(ids)
    if NIGHT in wanted:
        out.hypotheses[NIGHT] = night_feature(ids)
    if POLICE_DARK in wanted:
        if with_comparison and recorded:
            out.hypotheses[POLICE_DARK] = police_dark_feature(recorded, ids)
        else:
            out.dropped[POLICE_DARK] = ("ohne Vergleichsgruppe wäre die Lichtangabe eine "
                                        "Funktion der gezählten Unfälle selbst")
    for name in out.hypotheses:
        extra = [DARK_SHARE] if name == POLICE_DARK and DARK_SHARE in out.hypotheses else []
        out.baseline_for[name] = tuple(baseline + extra)
    out.notes.append("Sonnenauf- und -untergang sowie Dunkelheit: berechnet (NOAA-Algorithmus), "
                     "gemittelt über die Tage des Monats")
    return out
