"""How much room a null hypothesis has to change a feature, measured before anything is fitted.

A permutation test can only find an effect if the null it permutes against can actually move the
feature. Two of the core's nulls move it in different ways:

* `POSITIONS` exchanges positions *within one unit*, and with a stratum only within a stratum of
  that unit. If a feature is constant inside every (unit, stratum) cell -- darkness at a fixed
  clock hour, a school holiday at a fixed clock hour -- the null is empty and the test is
  vacuous, however many counts there are. Without a stratum the same question is asked of the
  whole unit: a feature that is constant over all positions of a unit cannot be moved either.
* `UNITS` exchanges whole feature arrays between units. If every unit carries the same array --
  the same public holidays in the same year, the same weather -- that null is empty instead.

`leverage` measures both shares for one feature and reports which one the assigned null depends
on. It costs nothing next to a permutation test, and it turns an unanswerable question into a
stated one: a hypothesis whose own null has no leverage is reported as untestable rather than as
absent.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from core.types import Feature

#: Below this share of movable cells (or of differing units) a null is treated as empty.
USABLE = 0.01


@dataclass(frozen=True)
class Leverage:
    """How much room a null has to change a feature.

    `within_strata` is the share of (unit, stratum) cells that hold more than one distinct
    feature value -- how often the stratified POSITIONS null has anything to exchange.
    `within_units` is the share of units whose feature is not constant over all positions --
    what the *unstratified* POSITIONS null can move. `between_units` is the share of units whose
    whole feature array differs from the first unit's -- how much the UNITS null has to
    exchange. A hypothesis whose chosen null has a leverage near zero cannot be tested, however
    much data there is.
    """
    hypothesis: str
    within_strata: float
    between_units: float
    null: str
    within_units: float = 0.0
    stratified: bool = True

    @property
    def decisive(self) -> float:
        """The one of the three numbers the assigned null actually depends on."""
        if self.null != "POSITIONS":
            return self.between_units
        return self.within_strata if self.stratified else self.within_units

    @property
    def usable(self) -> bool:
        return self.decisive > USABLE

    def as_dict(self) -> dict:
        return {"hypothese": self.hypothesis, "null": self.null,
                "beweglichkeit_in_schichten": self.within_strata,
                "beweglichkeit_in_einheiten": self.within_units,
                "beweglichkeit_zwischen_einheiten": self.between_units,
                "massgeblich": self.decisive, "testbar": self.usable}


def leverage(feature: Feature, stratum: Sequence[np.ndarray] | None, hypothesis: str,
             null: str) -> Leverage:
    """The leverage of one feature under one null (see `Leverage`).

    `stratum` is the per-unit label array of the stratum the POSITIONS null is confined to, in
    the same unit order as `feature.values`, or None for an unstratified null.
    """
    values = [np.asarray(v).reshape(len(v), -1) for v in feature.values]
    cells = movable = 0
    if stratum is not None:
        for row, labels in zip(values, stratum, strict=True):
            labels = np.asarray(labels)
            for label in np.unique(labels):
                block = row[labels == label]
                cells += 1
                movable += int(len(np.unique(block, axis=0)) > 1)
    within = movable / cells if cells else 0.0
    varying = sum(1 for row in values if len(np.unique(row, axis=0)) > 1)
    within_units = varying / len(values) if values else 0.0
    first = values[0] if values else np.zeros((0, 1))
    differing = sum(1 for row in values[1:] if row.shape != first.shape
                    or not np.array_equal(row, first))
    between = differing / max(len(values) - 1, 1)
    return Leverage(hypothesis=hypothesis, within_strata=within, between_units=between,
                    null=null, within_units=within_units, stratified=stratum is not None)
