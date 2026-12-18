"""The hypotheses of use case 5, as per-age-band features, and the null each is tested against.

The baseline is the publisher's own coarse tiling
-------------------------------------------------
Every hypothesis here has to beat `grobe_altersklasse`: a CATEGORICAL covariate that gives each
fine band the coarse band it belongs to (`sources.coarse_index`). That is not an invented
baseline -- it is the second tiling the agency publishes of the very same people. Anything a
hypothesis adds is therefore exactly what the *finer* publication is worth, which is the
question this use case asks.

Using the whole fine profile as a baseline instead would saturate the model: a categorical
covariate over all 32 positions can reproduce any profile, and then nothing is left to predict.

The three hypotheses
--------------------
* `bandbreite` -- how many years of life a band covers, logged. It is the same array in every
  unit, so its null is `POSITIONS`: within a coarse class, do wider bands simply hold
  proportionally more people? If that is all the fine bands say, the fine tiling is the coarse
  one spread by width, and nothing more.
* `nachbarprofil` -- the age profile of the **neighbouring** units under the same parent in the
  LOR hierarchy (the other planning rooms of the Bezirksregion, or the other regions of the
  Prognoseraum), summed, smoothed and logged, leaving the unit itself out. Its null is `UNITS`:
  exchanging whole arrays between units destroys the alignment between a place and its
  neighbourhood and nothing else.
* `fremdprofil` -- the placebo. Built exactly like `nachbarprofil`, but from the neighbourhood
  of a unit in a **different district**, matched by population rank. It carries the same shape,
  the same scale and the same counting noise; only the thing that matters -- that it belongs to
  this place -- is broken. A finding for `nachbarprofil` that also appears for `fremdprofil` is
  a statement about the construction, not about Berlin.
* `fremdprofil_im_bezirk` -- the second placebo, and the one that makes the first honest. A
  unit's neighbours lie in its own district, so under `evidence = GROUPS` the feature of a
  held-out room is built from counts of the held-out district: what is held out is the
  *relation*, not the data the feature is made of. This placebo keeps that property -- it is the
  neighbourhood profile of **another** unit of the same district, matched by population rank --
  and breaks only the correspondence. If `nachbarprofil` beats it, the correspondence is what
  carries the finding.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np

from berlinlib import panel
from berlinlib.leverage import Leverage, leverage
from core.types import Feature

from . import sources
from .dataset import AgePanel, Unit

#: The baseline covariate: the coarse age class the publisher puts this fine band into.
COARSE_CLASS = "grobe_altersklasse"

#: The hypotheses this use case can build.
BAND_WIDTH = "bandbreite"                   # CONTINUOUS: log years of life per band
NEIGHBOURS = "nachbarprofil"                # CONTINUOUS: the neighbourhood's age profile
PLACEBO = "fremdprofil"                     # CONTINUOUS: another district's neighbourhood
PLACEBO_NEAR = "fremdprofil_im_bezirk"      # CONTINUOUS: the same district's, but wrong place

ALL_HYPOTHESES = (BAND_WIDTH, NEIGHBOURS, PLACEBO, PLACEBO_NEAR)

#: Which null each hypothesis is tested against, and within which stratum.
#: `bandbreite` is constant across units, so only the POSITIONS null can move it; the two
#: profile features differ per unit, so only the UNITS null can.
NULL_FOR: Mapping[str, tuple[str, str | None]] = {
    BAND_WIDTH: ("POSITIONS", None),
    NEIGHBOURS: ("UNITS", None),
    PLACEBO: ("UNITS", None),
    PLACEBO_NEAR: ("UNITS", None),
}

#: What each hypothesis has to beat.
BASELINE_FOR: Mapping[str, tuple[str, ...]] = {
    BAND_WIDTH: (COARSE_CLASS,),
    NEIGHBOURS: (COARSE_CLASS,),
    PLACEBO: (COARSE_CLASS,),
    PLACEBO_NEAR: (COARSE_CLASS,),
}

#: Smoothing of a neighbourhood profile: half a person per band.
_PRIOR = 0.5


@dataclass
class FeatureSet:
    """The features of one build, the units they are defined on, and what was left out."""
    covariates: dict = field(default_factory=dict)
    hypotheses: dict = field(default_factory=dict)
    strata: dict = field(default_factory=dict)
    unit_ids: tuple = ()
    baseline_for: dict = field(default_factory=dict)
    pairs: dict = field(default_factory=dict)
    dropped: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(self.hypotheses)

    def as_dict(self) -> dict:
        return {"hypothesen": list(self.hypotheses), "kovariaten": list(self.covariates),
                "schichten": list(self.strata), "einheiten": len(self.unit_ids),
                "paare": {name: len(pairs) for name, pairs in self.pairs.items()},
                "entfallen": dict(self.dropped), "hinweise": list(self.notes)}


def coarse_class(index: Sequence[int], unit_ids: Sequence[str], levels: int) -> Feature:
    """Per age band: the coarse class the publisher aggregates it into, as a level."""
    values = np.asarray(index, dtype=np.int64)
    return panel.categorical_feature(unit_ids, lambda _u: values, levels=levels)


def band_width(bands: Sequence[sources.AgeBand], unit_ids: Sequence[str]) -> Feature:
    """Per age band: the log of how many years of life it covers.

    The same array in every unit -- a band's width is a property of the published axis, not of a
    place -- which is why its null exchanges positions, not units.
    """
    values = np.log(np.array([band.width for band in bands], dtype=np.float64))
    return panel.continuous_feature(unit_ids, lambda _u: values)


def _profile_of(units: Mapping[str, Unit], chosen: Sequence[str],
                positions: int) -> np.ndarray | None:
    """The smoothed log age profile of `chosen` taken together, or None if it is empty."""
    if not chosen:
        return None
    summed = np.zeros(positions, dtype=np.float64)
    for unit in chosen:
        summed += np.asarray(units[unit].profile, dtype=np.float64)
    total = summed.sum()
    if total <= 0:
        return None
    return np.log((summed + _PRIOR) / (total + _PRIOR * positions))


def neighbour_profiles(built: AgePanel) -> dict[str, np.ndarray | None]:
    """Per unit: the age profile of its neighbours under the same parent, leaving it out."""
    siblings = built.siblings()
    positions = len(built.bands)
    return {unit: _profile_of(built.units, siblings.get(unit, ()), positions)
            for unit in built.unit_ids}


def partner_pairs(built: AgePanel, *, same_district: bool) -> dict[str, str]:
    """Each unit mapped to another unit of nearly the same population.

    Units are sorted by population and each one is matched with the nearest unit in that order
    that satisfies `same_district`: a partner from the same district (the placebo that keeps the
    held-out fold) or from a different one (the placebo that keeps nothing but shape and noise).
    A unit with no such partner is reported as dropped.
    """
    units = built.units
    ordered = sorted(built.unit_ids, key=lambda u: (units[u].total, u))
    pairs: dict[str, str] = {}
    for position, unit in enumerate(ordered):
        for distance in range(1, len(ordered)):
            for other in (position - distance, position + distance):
                if not 0 <= other < len(ordered):
                    continue
                candidate = ordered[other]
                near = units[candidate].district == units[unit].district
                if near is same_district:
                    pairs[unit] = candidate
                    break
            if unit in pairs:
                break
    return pairs


def _missing(positions: int) -> np.ndarray:
    """An all-NaN array: a unit the core excludes from that feature's tasks."""
    return np.full(positions, np.nan)


def profile_feature(profiles: Mapping[str, np.ndarray | None], unit_ids: Sequence[str],
                    positions: int) -> Feature:
    """Per age band: the neighbourhood's share of that band."""
    return panel.continuous_feature(
        unit_ids, lambda u: profiles[u] if profiles.get(u) is not None else _missing(positions))


def placebo_feature(profiles: Mapping[str, np.ndarray | None], pairs: Mapping[str, str],
                    unit_ids: Sequence[str], positions: int) -> Feature:
    """Per age band: *another* place's neighbourhood share of that band."""
    def values(unit: str) -> np.ndarray:
        other = pairs.get(unit)
        profile = profiles.get(other) if other is not None else None
        return profile if profile is not None else _missing(positions)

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

def build(built: AgePanel, *, wanted: Sequence[str] = ALL_HYPOTHESES) -> FeatureSet:
    """Every requested hypothesis on the units of `built`."""
    ids = list(built.unit_ids)
    positions = len(built.bands)
    out = FeatureSet(unit_ids=tuple(ids))
    out.covariates = {COARSE_CLASS: coarse_class(built.index, ids, len(built.coarse))}
    profiles = neighbour_profiles(built)
    alone = [unit for unit in ids if profiles.get(unit) is None]
    if BAND_WIDTH in wanted:
        out.hypotheses[BAND_WIDTH] = band_width(built.bands, ids)
    if NEIGHBOURS in wanted:
        out.hypotheses[NEIGHBOURS] = profile_feature(profiles, ids, positions)
    for name, same in ((PLACEBO, False), (PLACEBO_NEAR, True)):
        if name not in wanted:
            continue
        pairs = partner_pairs(built, same_district=same)
        out.pairs[name] = pairs
        out.hypotheses[name] = placebo_feature(profiles, pairs, ids, positions)
        missing = [unit for unit in ids if unit not in pairs]
        if missing:
            out.dropped[f"{name}_ohne_partner"] = len(missing)
    out.baseline_for = {name: BASELINE_FOR.get(name, (COARSE_CLASS,)) for name in out.hypotheses}
    uses_profiles = any(name in out.hypotheses for name in (NEIGHBOURS, PLACEBO, PLACEBO_NEAR))
    if alone and uses_profiles:
        out.dropped["ohne_nachbarn"] = len(alone)
        out.notes.append(
            f"{len(alone)} von {len(ids)} Einheiten haben keine Nachbarn unter demselben "
            "übergeordneten Raum; für sie ist kein Nachbarprofil definiert (NaN), der Kern "
            "lässt sie bei diesen Aufgaben außen vor")
    out.notes.append(
        "Grundlage jeder Hypothese ist die grobe Altersklasse, also die zweite Einteilung "
        f"derselben Menschen, die das Amt selbst veröffentlicht ({len(built.coarse)} Klassen "
        f"gegen {positions} feine)")
    if PLACEBO in wanted:
        out.notes.append(
            "fremdprofil ist die Gegenprobe: dasselbe Nachbarprofil, aber aus einem anderen "
            "Bezirk – es darf nicht nachweisbar sein")
    if PLACEBO_NEAR in wanted:
        out.notes.append(
            "fremdprofil_im_bezirk ist die zweite Gegenprobe: ein Nachbarprofil aus demselben "
            "Bezirk, also aus derselben zurückgehaltenen Gruppe, aber vom falschen Ort – nur "
            "die Zuordnung ist zerstört")
    return out
