"""Layer 3: long count records to the core's `ReplicatedCounts`.

This is the only bridge between Berlin data and the recoverability core, and it is deliberately
dumb: it accumulates counts into (unit x position x replicate), accounts for every count it is
given, and builds the core's input type. Which unit, which position and which replicate a count
belongs to is the use case's decision, never this module's.

Accounting is the point. A count either lands in a unit at a position inside the axis, or it is
reported as dropped with a reason. A use case prints that account, so a reader can see that no
count silently disappeared -- the same discipline `data.counts` applies in the main pipeline.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from core.types import Feature, Replicate, ReplicatedCounts, Unit

from .errors import PanelProblem

CHANNEL = "main"


def independent(ids: Iterable[str]) -> tuple[Replicate, ...]:
    """Independent replicates with the given ids, in order."""
    return tuple(Replicate(id=str(i), kind="INDEPENDENT") for i in ids)


def pseudo(ids: Iterable[str], parent: str) -> tuple[Replicate, ...]:
    """Pseudo replicates of `parent`: two readings of the same thing (the two travel directions
    of a count station), which the core refuses to treat as independent evidence."""
    return tuple(Replicate(id=str(i), kind="PSEUDO", parent=parent) for i in ids)


@dataclass(frozen=True)
class PanelAccount:
    """Where every count offered to a panel went."""
    offered: int = 0
    assigned: int = 0
    outside_axis: int = 0
    unknown_unit: int = 0
    unknown_replicate: int = 0

    def __add__(self, other: PanelAccount) -> PanelAccount:
        return PanelAccount(*(getattr(self, f) + getattr(other, f) for f in
                              ("offered", "assigned", "outside_axis", "unknown_unit",
                               "unknown_replicate")))

    @property
    def balanced(self) -> bool:
        return self.offered == (self.assigned + self.outside_axis + self.unknown_unit
                                + self.unknown_replicate)

    def as_dict(self) -> dict[str, int]:
        return {"offered": self.offered, "assigned": self.assigned,
                "outside_axis": self.outside_axis, "unknown_unit": self.unknown_unit,
                "unknown_replicate": self.unknown_replicate}


@dataclass
class CountPanel:
    """Counts of units of a fixed length `length`, over a fixed list of replicates.

    A unit is declared once with its group; counts arrive in any order. Units not declared, or
    positions outside the axis, are counted in the account instead of raising, so one pass over
    a large source reports every problem at the end.
    """
    length: int
    replicates: tuple
    channel: str = CHANNEL
    _groups: dict = field(default_factory=dict, repr=False)
    _counts: dict = field(default_factory=dict, repr=False)
    account: PanelAccount = field(default=PanelAccount(), repr=False)

    def __post_init__(self) -> None:
        reps = tuple(self.replicates)
        problems = []
        if self.length < 1:
            problems.append(f"length {self.length} < 1")
        if not reps:
            problems.append("a panel needs at least one replicate")
        if len({r.id for r in reps}) != len(reps):
            problems.append("replicate ids are not unique")
        if problems:
            raise PanelProblem(problems)
        self.replicates = reps

    # --- declaring and filling ------------------------------------------------------------

    @property
    def replicate_ids(self) -> tuple[str, ...]:
        return tuple(r.id for r in self.replicates)

    @property
    def independent_ids(self) -> tuple[str, ...]:
        return tuple(r.id for r in self.replicates if r.kind == "INDEPENDENT")

    @property
    def unit_ids(self) -> tuple[str, ...]:
        """The declared units, sorted, which is the order every feature must follow."""
        return tuple(sorted(self._groups))

    def group_of(self, unit: str) -> str:
        return self._groups[unit]

    def declare(self, unit: str, group: str) -> None:
        """Declare a unit and its group; declaring it twice with different groups is a
        PanelProblem, because a unit belongs to exactly one held-out group."""
        known = self._groups.get(unit)
        if known is not None and known != group:
            raise PanelProblem([f"unit {unit!r} is declared in group {known!r} and {group!r}"])
        self._groups[unit] = group

    def _array(self, unit: str, replicate: str) -> np.ndarray:
        key = (replicate, unit)
        array = self._counts.get(key)
        if array is None:
            array = np.zeros(self.length, dtype=np.int64)
            self._counts[key] = array
        return array

    def add(self, unit: str, replicate: str, position: int, count: int = 1) -> None:
        """Add `count` at one position of one unit and replicate, accounting for it."""
        self.account += PanelAccount(offered=count)
        if replicate not in self.replicate_ids:
            self.account += PanelAccount(unknown_replicate=count)
            return
        if unit not in self._groups:
            self.account += PanelAccount(unknown_unit=count)
            return
        if not 0 <= position < self.length:
            self.account += PanelAccount(outside_axis=count)
            return
        self._array(unit, replicate)[position] += count
        self.account += PanelAccount(assigned=count)

    def add_profile(self, unit: str, replicate: str, counts: Sequence[int]) -> None:
        """Add a whole per-position profile of one unit and replicate."""
        values = np.asarray(counts, dtype=np.int64)
        if values.shape != (self.length,):
            raise PanelProblem([(f"unit {unit!r}: profile of length {values.size}, the axis "
                                 f"has {self.length} positions")])
        if (values < 0).any():
            raise PanelProblem([f"unit {unit!r}: negative count in the profile"])
        total = int(values.sum())
        self.account += PanelAccount(offered=total)
        if replicate not in self.replicate_ids:
            self.account += PanelAccount(unknown_replicate=total)
            return
        if unit not in self._groups:
            self.account += PanelAccount(unknown_unit=total)
            return
        self._array(unit, replicate)[:] += values
        self.account += PanelAccount(assigned=total)

    # --- selecting units ------------------------------------------------------------------

    def total(self, unit: str, replicate: str) -> int:
        array = self._counts.get((replicate, unit))
        return 0 if array is None else int(array.sum())

    def complete_units(self, min_total: int = 1) -> list[str]:
        """Units reaching `min_total` counts in **every** independent replicate.

        This is what evidence held out across replicates needs: a unit the analysis can score in
        the training replicate and in the test replicate.
        """
        return [u for u in self.unit_ids
                if all(self.total(u, r) >= min_total for r in self.independent_ids)]

    def filled_units(self, min_total: int = 1) -> list[str]:
        """Units reaching `min_total` counts summed over the independent replicates."""
        return [u for u in self.unit_ids
                if sum(self.total(u, r) for r in self.independent_ids) >= min_total]

    def keep(self, units: Iterable[str]) -> CountPanel:
        """A panel holding only `units` (counts and groups copied, the account kept)."""
        wanted = set(units)
        unknown = sorted(wanted - set(self._groups))
        if unknown:
            raise PanelProblem([f"unit {u!r} is not in the panel" for u in unknown[:5]])
        out = CountPanel(length=self.length, replicates=self.replicates, channel=self.channel)
        out._groups = {u: g for u, g in self._groups.items() if u in wanted}
        out._counts = {(r, u): a.copy() for (r, u), a in self._counts.items() if u in wanted}
        out.account = self.account
        return out

    # --- building the core's input ----------------------------------------------------------

    def profile(self, unit: str, replicate: str) -> np.ndarray:
        """A read-only view of one unit's counts in one replicate (zeros if it has none)."""
        array = self._counts.get((replicate, unit))
        return np.zeros(self.length, dtype=np.int64) if array is None else array

    def build(self, *, covariates: Mapping[str, Feature] | None = None,
              hypotheses: Mapping[str, Feature] | None = None,
              strata: Mapping[str, Sequence] | None = None,
              provenance: Mapping | None = None) -> ReplicatedCounts:
        """The `ReplicatedCounts` of this panel.

        Features and strata must be in `unit_ids` order; build them with `binary_feature` and
        its siblings, which take that order from the panel itself.
        """
        units = self.unit_ids
        if not units:
            raise PanelProblem(["the panel holds no unit"])
        records = [Unit(id=u, group=self._groups[u], length=self.length, anchor=0) for u in units]
        counts = {(r, self.channel): tuple(self.profile(u, r) for u in units)
                  for r in self.replicate_ids}
        return ReplicatedCounts(
            replicates=self.replicates, units=records, channels=(self.channel,), counts=counts,
            covariates=dict(covariates or {}), hypotheses=dict(hypotheses or {}),
            strata={name: tuple(values) for name, values in (strata or {}).items()},
            provenance=dict(provenance or {}))


# --- features over a panel's unit order ---------------------------------------------------

def _per_unit(unit_ids: Sequence[str], fn: Callable[[str], Sequence], dtype: Any) -> tuple:
    return tuple(np.asarray(fn(u), dtype=dtype) for u in unit_ids)


def binary_feature(unit_ids: Sequence[str], fn: Callable[[str], Sequence]) -> Feature:
    """A BINARY feature: `fn(unit)` gives 0/1 per position."""
    return Feature(kind="BINARY", values=_per_unit(unit_ids, fn, np.int64))


def categorical_feature(unit_ids: Sequence[str], fn: Callable[[str], Sequence],
                        levels: int) -> Feature:
    """A CATEGORICAL feature with `levels` levels: `fn(unit)` gives the level per position,
    -1 where there is none."""
    return Feature(kind="CATEGORICAL", values=_per_unit(unit_ids, fn, np.int64), levels=levels)


def continuous_feature(unit_ids: Sequence[str], fn: Callable[[str], Sequence]) -> Feature:
    """A CONTINUOUS feature: `fn(unit)` gives a number per position (NaN at every position of a
    unit without a value, which the core then excludes from that feature's tasks)."""
    return Feature(kind="CONTINUOUS", values=_per_unit(unit_ids, fn, np.float64))


def stratum(unit_ids: Sequence[str], fn: Callable[[str], Sequence]) -> tuple:
    """A stratum: `fn(unit)` gives an integer label per position; the POSITIONS null shuffles
    only within equal labels."""
    return _per_unit(unit_ids, fn, np.int64)
