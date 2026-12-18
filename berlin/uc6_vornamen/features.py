"""The hypotheses of use case 6, as per-office features, and the null they are tested against.

The headline hypothesis is deliberately not a claim about any particular district. It is the
*previous cohort's own profile*:

    vorjahresprofil[unit, office] = log( (count of this name in this office last year + 1/2)
                                       / (count of this name last year + 6) )

If knowing it predicts, for names whose first letter the fit never saw, how this year's
name-givings fall over the twelve offices -- beyond what the sheer size of the offices already
predicts -- then a name's office profile is reproducible. That is the strongest statement these
data can carry, and it is a statement about *registration*, not about residence (`dataset`).

The placebo makes the test falsifiable
--------------------------------------
`fremdprofil` is built exactly like `vorjahresprofil`, but from a **different** name of almost
the same frequency: the units are sorted by last year's total and neighbouring units are
swapped. It carries the same shape, the same scale and the same amount of counting noise, and
only the one thing that matters is broken -- the name it belongs to. A finding that appears for
`vorjahresprofil` and not for `fremdprofil` is about names; a finding that appears for both is
about the construction.

Why the null is UNITS
---------------------
Every unit carries a different array, and what is tested is the *alignment* between a name and
its past. Exchanging whole arrays between names (`UNITS`) destroys exactly that alignment and
nothing else -- a permuted array still says "large offices register more children". The
`POSITIONS` null would instead destroy the office sizes, which the baseline covariate already
accounts for, and would therefore test a question nobody asked. `berlinlib.leverage` measures
both before anything is computed.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np

from berlinlib import panel
from berlinlib.leverage import Leverage, leverage
from core.types import Feature

from . import sources
from .dataset import OFFICE_AXIS

#: The baseline covariate: how large the office is, which explains most of any profile.
OFFICE_SHARE = "standesamtanteil"

#: The hypotheses this use case can build.
PAST_PROFILE = "vorjahresprofil"            # CONTINUOUS: this name's profile last year
PLACEBO = "fremdprofil"                     # CONTINUOUS: another name's profile last year
RARE_PAST = "selten_x_vorjahresprofil"      # CONTINUOUS: the past profile of the rarer names

ALL_HYPOTHESES = (PAST_PROFILE, PLACEBO, RARE_PAST)

#: Which null each hypothesis is tested against, and within which stratum (none: the twelve
#: offices have no inner structure to keep).
NULL_FOR: Mapping[str, tuple[str, str | None]] = {
    PAST_PROFILE: ("UNITS", None),
    PLACEBO: ("UNITS", None),
    RARE_PAST: ("UNITS", None),
}

#: What each hypothesis has to beat. `selten_x_vorjahresprofil` asks whether the past profile
#: predicts *more* for rare names, so the past profile itself is part of its baseline.
BASELINE_FOR: Mapping[str, tuple[str, ...]] = {
    PAST_PROFILE: (OFFICE_SHARE,),
    PLACEBO: (OFFICE_SHARE,),
    RARE_PAST: (OFFICE_SHARE, PAST_PROFILE),
}

#: Smoothing of the reference profile: half a count per office, twelve halves in the total.
_PRIOR = 0.5


@dataclass
class FeatureSet:
    """The features of one build, the units they are defined on, and what was left out."""
    covariates: dict = field(default_factory=dict)
    hypotheses: dict = field(default_factory=dict)
    strata: dict = field(default_factory=dict)
    unit_ids: tuple = ()
    reference_year: int | None = None
    pairs: dict = field(default_factory=dict)
    dropped: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(self.hypotheses)

    def as_dict(self) -> dict:
        return {"hypothesen": list(self.hypotheses), "kovariaten": list(self.covariates),
                "schichten": list(self.strata), "einheiten": len(self.unit_ids),
                "referenzjahrgang": self.reference_year,
                "paare_fuer_fremdprofil": len(self.pairs),
                "entfallen": dict(self.dropped), "hinweise": list(self.notes)}


def office_share(cohort: sources.Cohort, unit_ids: Sequence[str]) -> Feature:
    """Per office: the log share of all visible name-givings it registered in `cohort`.

    It is the same array in every unit -- an office's size is a property of the office -- and it
    is the baseline every hypothesis has to beat.
    """
    totals = np.array([cohort.per_office.get(office, 0) for office in OFFICE_AXIS],
                      dtype=np.float64)
    total = totals.sum()
    share = (totals + _PRIOR) / (total + _PRIOR * len(OFFICE_AXIS)) if total > 0 else (
        np.full(len(OFFICE_AXIS), 1.0 / len(OFFICE_AXIS)))
    values = np.log(share)
    return panel.continuous_feature(unit_ids, lambda _u: values)


def profile_of(cohort: sources.Cohort, unit: str) -> np.ndarray | None:
    """One name's smoothed log profile over the offices in `cohort`, or None if it is not in it.

    The smoothing matters: an office the name is missing from holds "nobody or one child"
    (`sources`), so a log of zero would be both wrong and infinite.
    """
    name, sex = sources.split_unit(unit)
    counts = cohort.counts_of(name, sex)
    if not counts:
        return None
    values = np.array([counts.get(office, 0) for office in OFFICE_AXIS], dtype=np.float64)
    total = values.sum()
    if total <= 0:
        return None
    return np.log((values + _PRIOR) / (total + _PRIOR * len(OFFICE_AXIS)))


def _missing() -> np.ndarray:
    """An all-NaN array: a unit the core excludes from that feature's tasks."""
    return np.full(len(OFFICE_AXIS), np.nan)


def past_profiles(cohort: sources.Cohort,
                  unit_ids: Sequence[str]) -> dict[str, np.ndarray | None]:
    """Every unit's reference profile, None where the name is not in the reference cohort."""
    return {unit: profile_of(cohort, unit) for unit in unit_ids}


def placebo_pairs(cohort: sources.Cohort, unit_ids: Sequence[str]) -> dict[str, str]:
    """Pairs of equally common names, each unit mapped to the other one of its pair.

    Units are sorted by their total in the reference cohort and neighbours are swapped, so a
    placebo profile has very nearly the same total count -- and therefore the same noise -- as
    the profile it stands in for. With an odd number of units the last one has no partner and is
    reported as dropped.
    """
    known = [u for u in unit_ids if cohort.total_of(*sources.split_unit(u)) > 0]
    ordered = sorted(known, key=lambda u: (cohort.total_of(*sources.split_unit(u)), u))
    pairs: dict[str, str] = {}
    for first, second in zip(ordered[::2], ordered[1::2], strict=False):
        pairs[first], pairs[second] = second, first
    return pairs


def past_profile_feature(profiles: Mapping[str, np.ndarray | None],
                         unit_ids: Sequence[str]) -> Feature:
    """Per office: this name's share of that office in the reference cohort."""
    return panel.continuous_feature(
        unit_ids, lambda u: profiles[u] if profiles.get(u) is not None else _missing())


def placebo_feature(profiles: Mapping[str, np.ndarray | None], pairs: Mapping[str, str],
                    unit_ids: Sequence[str]) -> Feature:
    """Per office: *another* name's share of that office in the reference cohort."""
    def values(unit: str) -> np.ndarray:
        other = pairs.get(unit)
        profile = profiles.get(other) if other is not None else None
        return profile if profile is not None else _missing()

    return panel.continuous_feature(unit_ids, values)


def rarity(cohort: sources.Cohort, unit_ids: Sequence[str]) -> dict[str, float]:
    """How rare each name was in the reference cohort, centred and scaled over the units.

    Rare means a small total, so the sign is flipped: a positive value is a rarer name than
    average. Units without a reference total get 0, which makes their product feature NaN
    anyway (the past profile is missing for them).
    """
    totals = {u: cohort.total_of(*sources.split_unit(u)) for u in unit_ids}
    logs = {u: -np.log(float(t)) for u, t in totals.items() if t > 0}
    if not logs:
        return dict.fromkeys(unit_ids, 0.0)
    mean = float(np.mean(list(logs.values())))
    sd = float(np.std(list(logs.values()))) or 1.0
    return {u: (logs[u] - mean) / sd if u in logs else 0.0 for u in unit_ids}


def rare_past_feature(profiles: Mapping[str, np.ndarray | None], scale: Mapping[str, float],
                      unit_ids: Sequence[str]) -> Feature:
    """Per office: the reference profile multiplied by how rare the name is."""
    def values(unit: str) -> np.ndarray:
        profile = profiles.get(unit)
        return _missing() if profile is None else profile * scale.get(unit, 0.0)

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

def build(cohort: sources.Cohort, reference: sources.Cohort | None, unit_ids: Sequence[str], *,
          wanted: Sequence[str] = ALL_HYPOTHESES) -> FeatureSet:
    """Every requested hypothesis on the units given, from `reference` as the earlier cohort.

    Without a reference cohort no hypothesis can be built: all three of them are statements
    about the previous year. `dropped` then names them, and a run reports that instead of
    silently testing nothing.
    """
    ids = list(unit_ids)
    out = FeatureSet(unit_ids=tuple(ids),
                     reference_year=reference.year if reference is not None else None)
    out.covariates = {OFFICE_SHARE: office_share(cohort, ids)}
    if reference is None:
        out.dropped = {name: "kein Referenzjahrgang vorhanden" for name in wanted}
        out.notes.append("Ohne einen früheren Jahrgang ist keine der Hypothesen gebildet worden")
        return out
    profiles = past_profiles(reference, ids)
    unknown = [u for u in ids if profiles.get(u) is None]
    if PAST_PROFILE in wanted:
        out.hypotheses[PAST_PROFILE] = past_profile_feature(profiles, ids)
    if PLACEBO in wanted:
        out.pairs = placebo_pairs(reference, ids)
        out.hypotheses[PLACEBO] = placebo_feature(profiles, out.pairs, ids)
    if RARE_PAST in wanted:
        out.hypotheses[RARE_PAST] = rare_past_feature(profiles, rarity(reference, ids), ids)
    if unknown:
        out.dropped["ohne_vorjahr"] = len(unknown)
        out.notes.append(
            f"{len(unknown)} von {len(ids)} Namen kommen im Referenzjahrgang {reference.year} "
            "nicht vor; für sie ist keine Hypothese definiert (NaN), der Kern lässt sie bei "
            "diesen Aufgaben außen vor")
    out.notes.append(
        f"Referenzjahrgang ist {reference.year}: alle drei Hypothesen sind Aussagen über das "
        "Profil eines Namens im vorherigen Jahrgang")
    if PLACEBO in wanted:
        out.notes.append(
            "fremdprofil ist die Gegenprobe: dasselbe Profil, aber von einem anderen, nahezu "
            "gleich häufigen Namen – es darf nicht nachweisbar sein")
    return out
