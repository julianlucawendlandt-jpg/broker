"""Subgroup discovery: conjunctions of conditions on the encoded attributes.

This is the family that finds the cut points quartiles missed and the interactions nobody wrote
down. A condition is `attribute >= level` on an ordered attribute, or `attribute == level` on an
unordered one; a candidate is a conjunction of up to `subgroup_depth` conditions on distinct
attributes. The search is a beam over conjunctions, widened one condition at a time, scored by
the gain of the partition each conjunction defines.

Two rules keep the search honest rather than merely large:

* **One condition per attribute.** `a >= 2 AND a >= 3` is `a >= 3` with extra words, and a beam
  that is allowed such pairs spends its width on restatements.
* **The support rule applies to every node, not only to the leaves.** A conjunction whose
  smaller side has fallen below the minimum is not extended, because every extension of it is
  smaller still.

Depth is capped at three and the beam at the candidate budget, as specified: over 145 units a
deeper conjunction describes a handful of perturbations, and stability will reject it after the
search has already paid for it.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from .. import grouping
from . import Context, Proposal

NAME = "subgroup"
MAX_DEPTH = 3


@dataclass(frozen=True)
class Condition:
    """One test on one attribute, with the mask of the units that pass it."""

    attribute: str
    operator: str                   # ">=" | "=="
    level: int
    mask: np.ndarray

    @property
    def text(self) -> str:
        return f"{self.attribute}{self.operator}{self.level}"


def conditions_of(context: Context) -> list[Condition]:
    """Every condition the encoded attributes allow.

    An ordered attribute gives the thresholds `>= 1 .. >= levels - 1`, which between them
    express any upper or lower tail and, in a conjunction of two, any interval. An unordered one
    gives equality against each level, because a threshold on an arbitrary numbering would be an
    arbitrary grouping.
    """
    out: list[Condition] = []
    for field in context.layout.fields:
        levels = context.levels[field.name]
        if field.kind == "categorical":
            out += [Condition(field.name, "==", value, levels == value)
                    for value in range(field.levels)]
        else:
            out += [Condition(field.name, ">=", value, levels >= value)
                    for value in range(1, field.levels)]
    return out


def _label(parts: Sequence[Condition]) -> str:
    return " & ".join(c.text for c in parts)


class SubgroupModule:
    """Beam search over conjunctions; emits one proposal per conjunction it scored."""

    name = NAME

    def generate(self, context: Context, params: Mapping[str, Any], budget: Any,
                 rng: np.random.Generator) -> list[Proposal]:    # noqa: ARG002
        # `rng` is part of the Generator protocol. The beam is deterministic given the
        # units: ties break on the conjunction's text, never on a draw.
        depth = min(int(params.get("subgroup_depth", MAX_DEPTH)), MAX_DEPTH)
        beam_width = max(int(params.get("subgroup_beam", 24)), 1)
        min_side = int(params.get("min_support", 10))
        if depth < 1 or not context.layout.fields:
            return []
        pool = conditions_of(context)
        beam: list[tuple[Condition, ...]] = [(c,) for c in pool]
        found: dict[str, tuple[Condition, ...]] = {}
        for _ in range(depth):
            budget.check()
            viable = [parts for parts in beam
                      if _viable(parts, context.n_units, min_side)]
            if not viable:
                break
            for parts in viable:
                found.setdefault(_key(parts), parts)
            beam = _extend(_best(viable, context, beam_width), pool)
        return [Proposal(family=NAME, label=_shorten(_label(parts)),
                         members=np.flatnonzero(_mask(parts)),
                         detail=f"conjunction of {len(parts)} conditions: {_label(parts)}")
                for parts in found.values()]


def _mask(parts: Sequence[Condition]) -> np.ndarray:
    out = parts[0].mask.copy()
    for condition in parts[1:]:
        out &= condition.mask
    return out


def _viable(parts: Sequence[Condition], n_units: int, min_side: int) -> bool:
    inside = int(_mask(parts).sum())
    return min(inside, n_units - inside) >= min_side


def _key(parts: Sequence[Condition]) -> str:
    return " & ".join(sorted(c.text for c in parts))


def _best(parts: Sequence[tuple[Condition, ...]], context: Context,
          width: int) -> list[tuple[Condition, ...]]:
    """The `width` conjunctions with the largest gain, ties broken by their text so the beam
    does not depend on the order the conditions were enumerated in."""
    if len(parts) <= width:
        return list(parts)
    indicators = np.stack([_mask(p).astype(np.float64) for p in parts])
    gains = grouping.batch_gain(context.counts, indicators)
    order = sorted(range(len(parts)), key=lambda j: (-float(gains[j]), _key(parts[j])))
    return [parts[j] for j in order[:width]]


def _extend(beam: Sequence[tuple[Condition, ...]],
            pool: Sequence[Condition]) -> list[tuple[Condition, ...]]:
    seen: dict[str, tuple[Condition, ...]] = {}
    for parts in beam:
        used = {c.attribute for c in parts}
        for condition in pool:
            if condition.attribute in used:
                continue
            extended = (*parts, condition)
            seen.setdefault(_key(extended), extended)
    return list(seen.values())


def _shorten(text: str, limit: int = 76) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "\u2026"
