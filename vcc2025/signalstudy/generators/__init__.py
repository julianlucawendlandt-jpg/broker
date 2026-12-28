"""Layer 5: the candidate generators.

Every generator emits `Proposal`s: a named binary partition of the units it was given, as
positions into that unit list. The module turns a proposal into a `Candidate` by writing the
member set as a barcode artifact, scoring the grouping the artifact reads back, and letting the
framework's `patterns.choose` apply the minimum gain, the module-level redundancy walk and the
candidate cap.

A generator therefore decides *which* partitions are worth proposing and nothing else. It does
not score, does not de-duplicate and does not cap, because doing any of those inside a generator
would put a second selection rule next to the orchestrator's and make the run's stability
measurement mean less than it says.

Why binary: `encoding` explains it. A unit's string is fixed before the run, so a grouping whose
levels are discovered during the run can only be carried by the barcode slot, and the barcode
slot carries membership. A discovered banding is emitted as one proposal per band.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np

from ..encoding import Layout

#: Fewest units a proposal's smaller side may hold, unless the caller raises it. The module
#: passes the run's `min_support`, so this is only the floor a generator assumes when asked for
#: its own default.
MIN_SIDE = 10


@dataclass(frozen=True)
class Proposal:
    """A binary partition a generator offers, before any scoring.

    `members` are positions into the unit list the generator was given, which is the consumed
    prefix and not the whole dataset. `detail` is one line saying how the partition was built;
    it reaches `signal.tsv` unchanged, so it is the only record of a discovered candidate's
    rule.
    """

    family: str
    label: str
    members: np.ndarray
    detail: str

    def __post_init__(self) -> None:
        members = np.unique(np.asarray(self.members, dtype=np.int64))
        members.setflags(write=False)
        object.__setattr__(self, "members", members)

    def indicator(self, n_units: int) -> np.ndarray:
        out = np.zeros(n_units)
        out[self.members] = 1.0
        return out


@dataclass(frozen=True)
class Context:
    """What every generator may read: the units, their strings, the layout that describes them
    and the counts.

    `levels` holds each encoded attribute's level per unit, read back through the artifacts, so
    a generator that conditions on an attribute conditions on exactly what the hand-written
    candidate for that attribute was scored on.
    """

    unit_keys: tuple[str, ...]
    sequences: tuple[str, ...]
    layout: Layout
    counts: np.ndarray                      # (2, n_units, n_bins) int64
    levels: Mapping[str, np.ndarray]

    @property
    def n_units(self) -> int:
        return len(self.unit_keys)

    @property
    def n_bins(self) -> int:
        return int(self.counts.shape[2])

    def profiles(self, replicate: int = 0) -> np.ndarray:
        """The units' bin distributions of one replicate, rows summing to one.

        A unit with no reads in that replicate gets the pooled distribution, so a factorisation
        does not see a row of zeros as a shape.
        """
        part = np.asarray(self.counts[replicate], dtype=np.float64)
        totals = part.sum(axis=1, keepdims=True)
        pooled = part.sum(axis=0) / max(part.sum(), 1.0)
        out = np.divide(part, np.maximum(totals, 1.0))
        return np.where(totals > 0, out, pooled[None, :])


class Generator(Protocol):
    """What the module calls. `name` reaches the diagnostics; `generate` may be called many
    times per run, once per strength subsample, so it must be deterministic given its
    arguments."""

    name: str

    def generate(self, context: Context, params: Mapping[str, Any],
                 budget: Any, rng: np.random.Generator) -> list[Proposal]: ...


def balanced(members: Sequence[int], n_units: int, min_side: int = MIN_SIDE) -> bool:
    """Whether both sides of the partition reach the minimum support."""
    inside = len({int(m) for m in members})
    return min(inside, n_units - inside) >= min_side
