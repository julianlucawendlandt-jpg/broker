"""Layer 1: seed paths, so any single cell of any output table can be reproduced alone.

All randomness in this analysis derives from one root seed through the framework's
`core.rng.derive`, which keys a PCG64 generator on (seed, keys) and so never depends on call
order or on the process hash salt. This module adds the one thing the analysis needs on top:
a *named* key path that is both the generator's key and a string written into every output
row.

    path = SeedPath.root(20251218).then(phase="phase1", pert="TMSB4X", rep=7, m=100)
    gen = path.generator()          # the generator that drew this row's numbers
    row["seed_path"] = path.text    # "phase1/pert=TMSB4X/rep=7/m=100"

Reproducing one row in isolation means parsing `seed_path` back with `SeedPath.parse` and
calling `.generator()`: no other state is involved.
"""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field

import numpy as np
from core import rng

#: Separator between the segments of a seed path, and between a segment's name and value.
SEGMENT_SEP = "/"
VALUE_SEP = "="


@dataclass(frozen=True)
class SeedPath:
    """An immutable key path under a root seed.

    `segments` are (name, value) pairs in the order they were appended; the first segment is
    conventionally the phase. `text` renders them as "name=value/name=value", except for a
    segment whose name is "phase", which renders as its bare value so that paths read as
    "phase1/pert=.../rep=...".
    """

    root_seed: int
    segments: tuple[tuple[str, str], ...] = field(default=())

    @classmethod
    def root(cls, root_seed: int) -> SeedPath:
        """The empty path under `root_seed`."""
        return cls(root_seed=int(root_seed), segments=())

    @classmethod
    def parse(cls, root_seed: int, text: str) -> SeedPath:
        """The path `text` rendered under `root_seed`; the inverse of `.text`."""
        segments: list[tuple[str, str]] = []
        for part in text.split(SEGMENT_SEP):
            if not part:
                continue
            name, sep, value = part.partition(VALUE_SEP)
            segments.append((name, value) if sep else ("phase", name))
        return cls(root_seed=int(root_seed), segments=tuple(segments))

    def then(self, **keys: object) -> SeedPath:
        """This path with further segments appended, in the order the keywords are given.

        Keyword order is significant and preserved: `then(rep=1, m=25)` and `then(m=25, rep=1)`
        are different paths and draw different numbers.
        """
        extra = tuple((str(name), _render(value)) for name, value in keys.items())
        return SeedPath(root_seed=self.root_seed, segments=self.segments + extra)

    @property
    def text(self) -> str:
        """The path as it is written into an output row."""
        return SEGMENT_SEP.join(value if name == "phase" else f"{name}{VALUE_SEP}{value}"
                                for name, value in self.segments)

    @property
    def keys(self) -> tuple[str, ...]:
        """The keys handed to `core.rng.derive`: one string per segment, as rendered."""
        return tuple(value if name == "phase" else f"{name}{VALUE_SEP}{value}"
                     for name, value in self.segments)

    def generator(self) -> np.random.Generator:
        """The generator of this path (`core.rng.derive`)."""
        return rng.derive(self.root_seed, *self.keys)

    def seed(self) -> int:
        """An integer seed for a sub-unit that takes one (`core.rng.derive_seed`)."""
        return rng.derive_seed(self.root_seed, *self.keys)

    def __iter__(self) -> Iterator[tuple[str, str]]:
        return iter(self.segments)

    def __str__(self) -> str:
        return self.text


def _render(value: object) -> str:
    """A path value as a string: floats in a short, exact, locale-free form.

    Floats are rendered with `repr`, which round-trips, so a ladder level of 0.5 and one of
    0.50000000000000001 are different paths rather than silently the same one.
    """
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return repr(value)
    return str(value)
