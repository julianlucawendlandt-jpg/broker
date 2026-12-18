"""The published first-name lists, one JSON file per year.

    https://raw.githubusercontent.com/berlin/haeufige-vornamen-berlin/main/data/<year>/all_names.json

The file's own documentation string says exactly how it is built, and it is worth quoting,
because the whole use case turns on it:

    'common_names' contains the counts for all names with more than 1 occurrences per
    district+gender+position, indexed by district > gender > position. 'rare_names' containes
    the counts for all names with less or equal than 1 occurrences per district+gender+position,
    but more than 1 occurrences across all districts. 'unique_names' is the count for all names
    with less or equal than 1 occurrences across all disctricts.

Three consequences this module makes explicit rather than hiding:

1. `common_names` is *censored*: a missing (office, name, sex, position) cell means "nobody or
   one child", never "nobody". `Cohort.censored` holds, per name and sex, how much count mass
   was removed -- known in total, unknown in its place. `dataset` distributes it under four
   scenarios; the default distributes nothing.
2. The district is the **registry office of the birth**, i.e. in practice the hospital's
   district. Every reading of the office axis has to say so.
3. From 2017 the counts are per *position* in the name, so a child with three given names is
   counted three times. The counting unit here is therefore a **name-giving**, not a child, and
   years before and after 2017 are not comparable without saying which one is meant.
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from berlinlib import lor, numbers_de
from berlinlib.cache import Cache
from berlinlib.errors import DataProblem

RAW = "https://raw.githubusercontent.com/berlin/haeufige-vornamen-berlin/main/data/{year}/all_names.json"
REPOSITORY = "https://github.com/berlin/haeufige-vornamen-berlin"
CATALOGUE = "https://daten.berlin.de/datensaetze/liste-der-h-ufigen-vornamen-{year}"

ATTRIBUTION = (
    "Liste der häufigen Vornamen in Berlin: BerlinOnline GmbH, auf Basis von Daten des Berliner "
    "Landesamtes für Bürger- und Ordnungsangelegenheiten (Standesämter), Creative Commons "
    f"Namensnennung 3.0 Deutschland (CC BY 3.0 DE), {REPOSITORY}; Daten unverändert übernommen "
    "und je Name, Geschlecht und Standesamt über die Namensstellen aufsummiert."
)

#: The first year published, and the first year whose counts are per position in the name.
FIRST_YEAR = 2012
POSITION_FROM = 2017

#: The slug each district carries in the file -> the district's name (`berlinlib.lor`).
OFFICES: Mapping[str, str] = {
    "mitte": "Mitte",
    "friedrichshain-kreuzberg": "Friedrichshain-Kreuzberg",
    "pankow": "Pankow",
    "charlottenburg-wilmersdorf": "Charlottenburg-Wilmersdorf",
    "spandau": "Spandau",
    "steglitz-zehlendorf": "Steglitz-Zehlendorf",
    "tempelhof-schoeneberg": "Tempelhof-Schöneberg",
    "neukoelln": "Neukölln",
    "treptow-koepenick": "Treptow-Köpenick",
    "marzahn-hellersdorf": "Marzahn-Hellersdorf",
    "lichtenberg": "Lichtenberg",
    "reinickendorf": "Reinickendorf",
}

#: The sexes the file distinguishes.
FEMALE, MALE = "w", "m"
SEXES = (FEMALE, MALE)

#: The threshold the publisher suppresses at: a cell of at most this many children is removed.
SUPPRESSED_AT = 1


def unit_id(name: str, sex: str) -> str:
    """The id of one name-and-sex: `Marie/w`. Sex is part of it because the file counts the
    same spelling separately for girls and boys, and both occur."""
    return f"{name}/{sex}"


def split_unit(unit: str) -> tuple[str, str]:
    name, _, sex = unit.rpartition("/")
    return name, sex


def initial(unit: str) -> str:
    """The held-out group of a name: its first letter, upper case."""
    name, _sex = split_unit(unit)
    return name[:1].upper() if name else "?"


@dataclass
class Cohort:
    """One published year: the visible counts per office, and the mass removed from them.

    `visible[(name, sex)][office]` is a count of name-givings; an office missing from that
    mapping had at most one child with that name, not necessarily none. `censored[(name, sex)]`
    is how many name-givings of that name were removed from the per-office lists and published
    Berlin-wide only. `unique_total` is the count of names given at most once in all of Berlin,
    published as a single number without any name at all.
    """
    year: int
    visible: dict = field(default_factory=dict)
    censored: dict = field(default_factory=dict)
    unique_total: int = 0
    per_office: dict = field(default_factory=dict)
    positions_counted: bool = False
    unknown_office: int = 0
    documentation: str = ""

    @property
    def visible_total(self) -> int:
        return sum(sum(per.values()) for per in self.visible.values())

    @property
    def censored_total(self) -> int:
        return sum(self.censored.values())

    @property
    def total(self) -> int:
        """Every name-giving the file accounts for, visible or not."""
        return self.visible_total + self.censored_total + self.unique_total

    @property
    def visible_share(self) -> float:
        return self.visible_total / self.total if self.total else 0.0

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(sorted(unit_id(n, s) for n, s in self.visible))

    def counts_of(self, name: str, sex: str) -> Mapping[str, int]:
        return self.visible.get((name, sex), {})

    def total_of(self, name: str, sex: str) -> int:
        """The visible total of one name and sex over all offices."""
        return sum(self.counts_of(name, sex).values())

    def as_dict(self) -> dict[str, Any]:
        return {"jahr": self.year, "namen": len(self.visible),
                "sichtbar": self.visible_total, "entfernt_mit_namen": self.censored_total,
                "entfernt_ohne_namen": self.unique_total, "gesamt": self.total,
                "anteil_sichtbar": self.visible_share,
                "stellen_gezaehlt": self.positions_counted,
                "unbekanntes_standesamt": self.unknown_office,
                "je_standesamt": dict(sorted(self.per_office.items()))}

    def summary(self) -> str:
        return (f"{self.year}: {numbers_de.thousands(self.visible_total)} Namensnennungen "
                f"sichtbar in {len(self.visible)} Namen, "
                f"{numbers_de.thousands(self.censored_total)} nur berlinweit, "
                f"{numbers_de.thousands(self.unique_total)} nur als Zahl "
                f"({self.visible_share:.1%} sichtbar)")


def _sum_counts(node: Any) -> int:
    """The count under one node of the file, over however many levels of position it has."""
    if isinstance(node, Mapping):
        return sum(_sum_counts(v) for v in node.values())
    if isinstance(node, bool) or not isinstance(node, int):
        raise DataProblem([f"count {node!r} is not a whole number"])
    return node


def _has_positions(common: Mapping) -> bool:
    for names in common.values():
        for sexes in names.values():
            for node in sexes.values():
                return isinstance(node, Mapping)
    return False


def parse(payload: Mapping[str, Any], year: int) -> Cohort:
    """One year's file as a `Cohort`; raises DataProblem if its structure is not the documented
    one."""
    missing = [k for k in ("common_names", "rare_names", "unique_names") if k not in payload]
    if missing:
        raise DataProblem([f"the file of {year} has no {k!r}" for k in missing])
    common = payload["common_names"]
    if not isinstance(common, Mapping) or not common:
        raise DataProblem([f"the file of {year} holds no district in 'common_names'"])
    cohort = Cohort(year=year, positions_counted=_has_positions(common),
                    documentation=str(payload.get("documentation", "")),
                    unique_total=int(payload["unique_names"]))
    for slug, names in common.items():
        office = OFFICES.get(slug)
        if office is None:
            cohort.unknown_office += _sum_counts(names)
            continue
        for name, sexes in names.items():
            for sex, node in sexes.items():
                if sex not in SEXES:
                    cohort.unknown_office += _sum_counts(node)
                    continue
                count = _sum_counts(node)
                cohort.visible.setdefault((name, sex), {})[office] = count
                cohort.per_office[office] = cohort.per_office.get(office, 0) + count
    for name, sexes in payload["rare_names"].items():
        for sex, node in sexes.items():
            if sex in SEXES:
                key = (name, sex)
                cohort.censored[key] = cohort.censored.get(key, 0) + _sum_counts(node)
    for office in OFFICES.values():
        cohort.per_office.setdefault(office, 0)
    return cohort


def cohort(cache: Cache, year: int, *, refresh: bool = False) -> Cohort:
    """One year, downloaded once and then read from the cache."""
    if year < FIRST_YEAR:
        raise DataProblem([f"the lists start in {FIRST_YEAR}, not {year}"])
    path = cache.fetch(RAW.format(year=year), f"vornamen_{year}.json", expect="json",
                       refresh=refresh,
                       remedy=f"open {CATALOGUE.format(year=year)} and save the JSON resource "
                              f"as vornamen_{year}.json in the cache")
    return parse(json.loads(path.read_text(encoding="utf-8")), year)


def cohorts(cache: Cache, years: Sequence[int], *, refresh: bool = False) -> dict[int, Cohort]:
    """Several years, in the order given."""
    return {int(y): cohort(cache, int(y), refresh=refresh) for y in sorted({int(y)
                                                                           for y in years})}


def source_record(read: Mapping[int, Cohort]) -> dict[str, Any]:
    """The provenance block of this source."""
    return {
        "vornamen": {
            "urls": [RAW.format(year=y) for y in sorted(read)],
            "catalogue": [CATALOGUE.format(year=y) for y in sorted(read)],
            "repository": REPOSITORY,
            "licence": "CC BY 3.0 DE",
            "attribution": ATTRIBUTION,
            "years": sorted(read),
            "cohorts": {str(y): c.as_dict() for y, c in sorted(read.items())},
            "note": ("Bezirk = Standesamt der Beurkundung (Geburtsort), nicht Wohnort; "
                     f"Zellen mit höchstens {SUPPRESSED_AT} Kind sind aus den Bezirkslisten "
                     "entfernt; ab 2017 zählt die Datei Namensnennungen je Namensstelle, "
                     "nicht Kinder"),
        },
        "bezirke": {"source": "berlinlib.lor", "count": len(lor.NAMES)},
    }
