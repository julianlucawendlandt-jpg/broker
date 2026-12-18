"""The hypotheses of use case 3, as per-hour features, and the null they are tested against.

A hypothesis here is a property of a *clock hour of a district-month*: that hour was dark, that
hour held sunrise or sunset, that hour belongs to the night. The core then asks whether knowing
it predicts, in districts the fit never saw, at which hour of the day the thefts were reported.

Why there is no hour-of-day covariate
-------------------------------------
The positional axis *is* the clock hour. A categorical covariate over all 24 hours would fit the
axis exactly and leave nothing for any hypothesis to explain -- the model would be saturated. The
baseline is therefore the coarse `tagesabschnitt`: four blocks of six hours. It absorbs the
obvious "more is stolen in the evening than at four in the morning", and a hypothesis has to
beat *that*.

Why darkness is tested between units and night within them
----------------------------------------------------------
`nacht` is the same array in every unit (22:00 is night in January and in July), so the `UNITS`
null, which exchanges whole arrays between units, has nothing to exchange; the unstratified
`POSITIONS` null, which exchanges the hours inside one month, does.

`dunkel_anteil` is the opposite: inside a month it varies over the hours, but its interesting
part is the *seasonal shift* -- in December 17:00 is dark, in June it is not. Under the `UNITS`
null every permuted array still says "the middle of the night is dark", so only the alignment
with **this** month's sunset is destroyed. That is the sharper and the honest test, and it is
why darkness is assigned to `UNITS` here. `berlinlib.leverage` measures both before anything is
computed.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from statistics import mean

import numpy as np

from berlinlib import panel, solar
from berlinlib.leverage import Leverage, leverage
from berlinlib.timeaxis import HOURS_OF_DAY
from core.types import Feature

from .dataset import MonthUnit

#: The baseline covariate: four blocks of six hours (night, morning, afternoon, evening).
DAY_PART = "tagesabschnitt"
DAY_PARTS = ("00–05 Uhr", "06–11 Uhr", "12–17 Uhr", "18–23 Uhr")

#: The hypotheses this use case can build.
DARK_SHARE = "dunkel_anteil"     # CONTINUOUS: share of the month's days on which it was dark
DARK = "dunkelheit"              # BINARY: dark for most of that hour in the middle of the month
TWILIGHT = "daemmerung"          # BINARY: that hour holds sunrise or sunset
NIGHT = "nacht"                  # BINARY: 22:00 .. 04:59

ALL_HYPOTHESES = (DARK_SHARE, DARK, TWILIGHT, NIGHT)

#: The hours `nacht` covers.
NIGHT_HOURS = (22, 23, 0, 1, 2, 3, 4)

#: Which null each hypothesis is tested against, and within which stratum (none here: the axis
#: has 24 positions and no inner structure to keep).
NULL_FOR: Mapping[str, tuple[str, str | None]] = {
    DARK_SHARE: ("UNITS", None),
    DARK: ("UNITS", None),
    TWILIGHT: ("UNITS", None),
    NIGHT: ("POSITIONS", None),
}


@dataclass
class FeatureSet:
    """The features of one build, the units they are defined on, and what was left out."""
    covariates: dict = field(default_factory=dict)
    hypotheses: dict = field(default_factory=dict)
    strata: dict = field(default_factory=dict)
    unit_ids: tuple = ()
    dropped: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(self.hypotheses)

    def as_dict(self) -> dict:
        return {"hypothesen": list(self.hypotheses), "kovariaten": list(self.covariates),
                "schichten": list(self.strata), "einheiten": len(self.unit_ids),
                "entfallen": dict(self.dropped), "hinweise": list(self.notes)}


def day_part_index() -> np.ndarray:
    """The six-hour block of every one of the 24 positions."""
    return np.array([hour // 6 for hour in range(HOURS_OF_DAY)], dtype=np.int64)


def baseline(unit_ids: Sequence[str]) -> dict[str, Feature]:
    """The baseline covariate: the six-hour block of the day.

    It depends on the position alone, so it is the same in both designs and in every year.
    """
    blocks = day_part_index()
    return {DAY_PART: panel.categorical_feature(unit_ids, lambda _u: blocks, levels=4)}


def dark_share_feature(units: Mapping[str, MonthUnit], unit_ids: Sequence[str]) -> Feature:
    """Per hour: the mean share of that hour that was dark over the month's days."""
    values = {u: np.array([mean(solar.dark_fraction(day, hour) for day in units[u].days())
                           for hour in range(HOURS_OF_DAY)], dtype=np.float64)
              for u in unit_ids}
    return panel.continuous_feature(unit_ids, lambda u: values[u])


def dark_feature(units: Mapping[str, MonthUnit], unit_ids: Sequence[str]) -> Feature:
    """Per hour: whether the sun was down for most of it, in the middle of the month."""
    values = {u: np.array([int(solar.is_dark(units[u].middle_day(), hour))
                           for hour in range(HOURS_OF_DAY)], dtype=np.int64)
              for u in unit_ids}
    return panel.binary_feature(unit_ids, lambda u: values[u])


def twilight_feature(units: Mapping[str, MonthUnit], unit_ids: Sequence[str]) -> Feature:
    """Per hour: whether sunrise or sunset falls inside it, in the middle of the month."""
    def values(unit_id: str) -> np.ndarray:
        rise, set_ = solar.sun_times(units[unit_id].middle_day())
        hours = {moment.hour for moment in (rise, set_) if moment is not None}
        return np.array([int(hour in hours) for hour in range(HOURS_OF_DAY)], dtype=np.int64)

    return panel.binary_feature(unit_ids, values)


def night_feature(unit_ids: Sequence[str]) -> Feature:
    """Per hour: whether it belongs to the night, by the clock and not by the sun."""
    flags = np.array([int(hour in NIGHT_HOURS) for hour in range(HOURS_OF_DAY)], dtype=np.int64)
    return panel.binary_feature(unit_ids, lambda _u: flags)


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

def build(units: Mapping[str, MonthUnit], unit_ids: Sequence[str], *,
          wanted: Sequence[str] = ALL_HYPOTHESES) -> FeatureSet:
    """Every requested hypothesis, on the units given.

    Nothing here needs a download: sunrise, sunset and darkness are computed (`berlinlib.solar`),
    the night is a definition. A build can therefore not fail on an unreachable source -- the
    `dropped` field stays empty, and is kept only so every use case reports the same shape.
    """
    ids = list(unit_ids)
    out = FeatureSet(unit_ids=tuple(ids))
    if DARK_SHARE in wanted:
        out.hypotheses[DARK_SHARE] = dark_share_feature(units, ids)
    if DARK in wanted:
        out.hypotheses[DARK] = dark_feature(units, ids)
    if TWILIGHT in wanted:
        out.hypotheses[TWILIGHT] = twilight_feature(units, ids)
    if NIGHT in wanted:
        out.hypotheses[NIGHT] = night_feature(ids)
    out.covariates = baseline(ids)
    out.notes.append("Sonnenauf- und -untergang sowie Dunkelheit: berechnet (NOAA-Algorithmus), "
                     "keine externe Quelle")
    return out
