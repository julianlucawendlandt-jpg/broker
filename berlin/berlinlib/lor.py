"""Layer 1: Berlin's districts and the LOR key, as reference data.

Several open datasets name a place by its **LOR key** (Lebensweltlich orientierte Räume, 2021):
an eight-digit number whose first two digits are the district, the first four the
Prognoseraum, the first six the Bezirksregion and all eight the Planungsraum. The police
bicycle-theft file carries nothing but that key; the fire brigade's mission file carries the
district by name. Both are mapped here, once, so no use case has to keep its own table.

The numbering is the official one (verified against the WFS layer `lor_2021:a_lor_plr_2021`,
attribute `bez`). It is stable: the 2021 reform renumbered the planning rooms, not the
districts.
"""
from __future__ import annotations

from collections.abc import Mapping

#: District number -> district name, as Berlin spells it.
DISTRICTS: Mapping[str, str] = {
    "01": "Mitte",
    "02": "Friedrichshain-Kreuzberg",
    "03": "Pankow",
    "04": "Charlottenburg-Wilmersdorf",
    "05": "Spandau",
    "06": "Steglitz-Zehlendorf",
    "07": "Tempelhof-Schöneberg",
    "08": "Neukölln",
    "09": "Treptow-Köpenick",
    "10": "Marzahn-Hellersdorf",
    "11": "Lichtenberg",
    "12": "Reinickendorf",
}

#: The twelve district names, alphabetically (the order a report lists them in).
NAMES: tuple[str, ...] = tuple(sorted(DISTRICTS.values()))

#: The length of each level of the key.
PLANNING_ROOM, REGION, PROGNOSIS_SPACE, DISTRICT = 8, 6, 4, 2


def district_id(lor: str) -> str | None:
    """The district number of an LOR key, or None if the key is not one."""
    key = lor.strip()
    if len(key) < DISTRICT or not key[:DISTRICT].isdigit():
        return None
    return key[:DISTRICT] if key[:DISTRICT] in DISTRICTS else None


def district_name(lor: str) -> str | None:
    """The district of an LOR key by name, or None if the key is not one."""
    found = district_id(lor)
    return DISTRICTS[found] if found is not None else None


def region_id(lor: str) -> str | None:
    """The Bezirksregion (six digits) of an LOR key, or None if the key is too short."""
    key = lor.strip()
    if len(key) < REGION or not key[:REGION].isdigit() or district_id(key) is None:
        return None
    return key[:REGION]
