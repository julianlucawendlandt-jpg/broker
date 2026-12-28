"""Layer 2: a perturbation's properties as a string, and the artifacts that read them back.

**Why a string at all.** The framework's discovery contract does not accept an arbitrary label
vector as a candidate. A `Candidate` carries a *learned artifact* â€” a `kmer_set`, `pwm`,
`shapelet` or `gapped_pair` â€” and the orchestrator derives the candidate's per-unit values from
it with `learned.score_artifact` against the unit's sequence. Those values are what `screen`
tests for constancy and what `drop_redundant_candidates` correlates. A module that scored one
quantity and shipped an artifact describing another would be ranked on the first and
de-duplicated on the second, and the single-run design the specification relies on would not
hold.

So the grouping has to live in the sequence. This module builds, once, a short ACGT string per
perturbation that encodes every pre-registered attribute, and gives back the artifacts that
recover those encodings exactly. Two encodings are enough for everything this study needs:

* **A unary level field** per attribute: level `l` is written as `l` copies of `C` followed by
  padding `A`, in a fixed slot. The artifact `kmer_set(k=1, kmers=["C"], mode="count")` windowed
  to that slot returns exactly `l`. This carries an *ordered, multi-level* grouping, which is
  what a quartile candidate is, and its cut points are therefore frozen into the data at build
  time rather than refitted on every subsample.
* **A barcode field**: each unit's own 4-symbol-alphabet code in a fixed slot. The artifact
  `kmer_set(k=width, kmers=[...], mode="presence")` windowed to that slot returns 1 for exactly
  the listed units. This carries an *arbitrary binary* partition, which is what a discovered
  candidate is.

**The limit this leaves, stated plainly.** A unit's sequence is fixed before the run starts, so
a multi-level grouping can only be carried if its levels were known at build time. Discovered
candidates are therefore binary: a gene set, a subgroup conjunction, a cluster, one band of a
factor's loadings. A discovered four-band grouping is emitted as its four band indicators rather
than as one four-level grouping. Discovered candidates are also *extensional* â€” the artifact
lists the members it found rather than the rule that found them, so it does not generalise to a
unit the run never saw. That is why stability across subsamples, which re-derives the rule and
matches candidates by overlap (`module.merge`), is the selection control and the artifact is
only the record.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property

import numpy as np
from core.types import content_hash
from data.adapters.utils.learned import ALPHABET, score_artifact, validate_artifact

from . import attributes as pre
from .errors import EncodingError

#: The symbol a unary level field counts, and the one it pads with. Both are letters of
#: `learned.ALPHABET`, which `data_of` fixes for every unit of every discovery run.
LEVEL_SYMBOL = "C"
PAD_SYMBOL = "A"

#: `learned` caps a kmer_set at this many k-mers, so a barcode artifact can name no more
#: members than this. With 145 perturbations it is never reached; the transposed mapping over
#: genes does reach it, and `barcode_artifact` refuses rather than truncating.
MAX_MEMBERS = 4096

#: A barcode is at least this wide, so that the slot stays readable in a dumped sequence.
MIN_BARCODE_WIDTH = 4

ARTIFACT_SCHEMA = 1


# --- Fields --------------------------------------------------------------------------------

@dataclass(frozen=True)
class LevelField:
    """One attribute's slot in the unit string, as a unary count of `LEVEL_SYMBOL`.

    `cut_points` are the upper edges that produced the levels of a quantile attribute (empty for
    a binary or categorical one); `level_labels` names each level for the report; `group_sizes`
    is how many units landed in each.
    """

    name: str
    kind: str
    start: int
    levels: int
    cut_points: tuple[float, ...] = ()
    level_labels: tuple[str, ...] = ()
    group_sizes: tuple[int, ...] = ()
    note: str = ""

    @property
    def width(self) -> int:
        """Symbols the slot occupies: the largest level, since level 0 writes no symbol."""
        return self.levels - 1

    @property
    def end(self) -> int:
        return self.start + self.width

    @property
    def window(self) -> dict[str, object]:
        return {"anchor": "start", "start": self.start, "end": self.end}

    @property
    def artifact(self) -> dict[str, object]:
        """The artifact whose value is this field's level, for every unit."""
        return {"kind": "kmer_set", "schema": ARTIFACT_SCHEMA, "k": 1, "kmers": [LEVEL_SYMBOL],
                "mode": "count", "window": dict(self.window)}

    def encode(self, level: int) -> str:
        if not 0 <= level < self.levels:
            raise EncodingError(f"{self.name}: level {level} outside 0 .. {self.levels - 1}")
        return LEVEL_SYMBOL * level + PAD_SYMBOL * (self.width - level)

    def as_dict(self) -> dict[str, object]:
        return {"name": self.name, "kind": self.kind, "start": self.start, "width": self.width,
                "levels": self.levels, "cut_points": list(self.cut_points),
                "level_labels": list(self.level_labels), "group_sizes": list(self.group_sizes),
                "note": self.note}


@dataclass(frozen=True)
class Barcode:
    """The slot holding each unit's own code, which lets an arbitrary binary partition of the
    units be written as the set of its members' codes."""

    start: int
    width: int
    alphabet: str = ALPHABET

    @property
    def end(self) -> int:
        return self.start + self.width

    @property
    def window(self) -> dict[str, object]:
        return {"anchor": "start", "start": self.start, "end": self.end}

    def code(self, position: int) -> str:
        """The code of the unit at `position`, most significant symbol first."""
        if not 0 <= position < len(self.alphabet) ** self.width:
            raise EncodingError(f"unit {position} does not fit a barcode of width {self.width}")
        out = []
        for _ in range(self.width):
            position, digit = divmod(position, len(self.alphabet))
            out.append(self.alphabet[digit])
        return "".join(reversed(out))

    def artifact(self, codes: Sequence[str]) -> dict[str, object]:
        """The artifact whose value is 1 for exactly the units whose code is listed."""
        wanted = sorted(set(codes))
        if not wanted:
            raise EncodingError("a barcode artifact needs at least one member")
        if len(wanted) > MAX_MEMBERS:
            raise EncodingError(f"a barcode artifact names {len(wanted)} members, above the "
                                f"{MAX_MEMBERS} a kmer_set allows")
        bad = [c for c in wanted if len(c) != self.width or set(c) - set(self.alphabet)]
        if bad:
            raise EncodingError(f"{bad[0]!r} is not a width-{self.width} code over "
                                f"{self.alphabet}")
        return {"kind": "kmer_set", "schema": ARTIFACT_SCHEMA, "k": self.width,
                "kmers": wanted, "mode": "presence", "window": dict(self.window)}

    def values(self, codes: np.ndarray, artifact: Mapping[str, object]) -> np.ndarray:
        """The artifact's value per unit, from the units' own codes rather than their sequences.
        `score_artifact` re-encodes every unit's whole string for every artifact it scores, which
        is linear in candidates times units and dominates a run over tens of thousands of units.
        A barcode artifact has exactly one placement in its window, so its value is membership of
        the unit's code in the named set and nothing else. `module._score` checks the two agree
        on the first artifact of every call, so the shortcut is verified at run time rather than
        asserted in a comment.
        """
        wanted = artifact.get("kmers", ())
        return np.isin(np.asarray(codes, dtype=str),
                       np.asarray(list(wanted), dtype=str)).astype(np.float64)
    def codes_in(self, sequences: Sequence[str]) -> np.ndarray:
        """Each unit's own code, sliced out of its string."""
        return np.array([s[self.start:self.end] for s in sequences], dtype=str)
    def members_of(self, artifact: Mapping[str, object]) -> frozenset[str]:
        """The codes an artifact of this slot names; empty for an artifact of another slot."""
        if artifact.get("kind") != "kmer_set" or artifact.get("window") != self.window:
            return frozenset()
        return frozenset(str(m) for m in artifact.get("kmers", ()))   # type: ignore[union-attr]

    def as_dict(self) -> dict[str, object]:
        return {"start": self.start, "width": self.width, "alphabet": self.alphabet}


def barcode_width(n_units: int, alphabet: str = ALPHABET) -> int:
    """The narrowest barcode that gives every unit a distinct code, at least
    `MIN_BARCODE_WIDTH`."""
    needed = 1 if n_units <= 1 else math.ceil(math.log(n_units, len(alphabet)) - 1e-12)
    return max(MIN_BARCODE_WIDTH, int(needed))


# --- Levels from values --------------------------------------------------------------------

def _collapse(labels: np.ndarray, min_support: int) -> np.ndarray:
    """Merge each level below `min_support` into its nearest occupied neighbour, repeatedly,
    and renumber the survivors from 0 upwards keeping their order.

    Ordered levels, so the neighbour is the adjacent level; the smaller neighbour wins a tie,
    which keeps the collapse deterministic and independent of the direction of the scan.
    """
    out = np.asarray(labels, dtype=np.int64).copy()
    while True:
        present = np.unique(out)
        if len(present) <= 1:
            return _renumber(out)
        sizes = {int(v): int((out == v).sum()) for v in present}
        weakest = min((s, v) for v, s in sizes.items())
        if weakest[0] >= min_support:
            return _renumber(out)
        value = weakest[1]
        order = list(present)
        at = order.index(value)
        below = order[at - 1] if at > 0 else None
        above = order[at + 1] if at + 1 < len(order) else None
        if below is None:
            target = above
        elif above is None:
            target = below
        else:
            target = below if sizes[int(below)] <= sizes[int(above)] else above
        out[out == value] = target


def _renumber(labels: np.ndarray) -> np.ndarray:
    present = np.unique(labels)
    return np.searchsorted(present, labels).astype(np.int64)


def quantile_levels(values: np.ndarray, n_quantiles: int, min_support: int
                    ) -> tuple[np.ndarray, tuple[float, ...]]:
    """(the level of each unit, the cut points used).

    The edges are the sample quantiles of the values; ties collapse edges, so an attribute whose
    values repeat gets fewer levels than asked for rather than empty ones. Levels below
    `min_support` are merged into a neighbour, and the cut points reported are the ones that
    survive the merge, so the report describes the grouping that was actually scored.

    Bins are `(-inf, e0], (e0, e1], ...`: a unit sitting exactly on a cut edge falls in the bin
    below it. With the edge above instead, an attribute with a mass of units at one value  -  a
    zero-inflated one, say  -  puts that whole mass and the tail the cut was meant to separate into
    the same bin, and the attribute silently becomes constant.
    """
    x = np.asarray(values, dtype=np.float64)
    if not np.isfinite(x).all():
        raise EncodingError("a quantile attribute holds a non-finite value")
    edges = np.unique(np.quantile(x, np.linspace(0.0, 1.0, int(n_quantiles) + 1)[1:-1]))
    raw = np.searchsorted(edges, x, side="left").astype(np.int64)
    levels = _collapse(raw, min_support)
    kept = sorted({int(raw[levels == v].max()) for v in np.unique(levels)})[:-1]
    return levels, tuple(float(edges[j]) for j in kept if j < len(edges))


def categorical_levels(values: Sequence[str], min_support: int
                       ) -> tuple[np.ndarray, tuple[str, ...]]:
    """(the level of each unit, the name of each level).

    Levels are ordered by size, largest first, so that collapsing the rare ones puts them
    together at the end under one `other` label. An ordinal reading of the result is meaningless
    and the report says so; the gain does not read the labels as ordered, only the redundancy
    filter's Spearman rho does.
    """
    names = [str(v) for v in values]
    counts: dict[str, int] = {}
    for name in names:
        counts[name] = counts.get(name, 0) + 1
    order = sorted(counts, key=lambda n: (-counts[n], n))
    big = [n for n in order if counts[n] >= min_support]
    rest = [n for n in order if counts[n] < min_support]
    if rest and sum(counts[n] for n in rest) >= min_support:
        mapping = {n: j for j, n in enumerate(big)}
        mapping.update(dict.fromkeys(rest, len(big)))
        labels = [f"{n} ({counts[n]})" for n in big] + [f"other ({len(rest)} levels)"]
    else:
        keep = big or order[:1]
        mapping = {n: j for j, n in enumerate(keep)}
        mapping.update(dict.fromkeys((n for n in order if n not in mapping), len(keep) - 1))
        labels = [f"{n} ({counts[n]})" for n in keep]
    return (np.array([mapping[n] for n in names], dtype=np.int64), tuple(labels))


def binary_levels(values: Sequence[object]) -> np.ndarray:
    """The level of each unit for a binary attribute: 1 for a true value, 0 otherwise."""
    return np.array([1 if _truth(v) else 0 for v in values], dtype=np.int64)


def _truth(value: object) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes", "t"}
    return bool(value)


# --- The layout ------------------------------------------------------------------------------

@dataclass(frozen=True)
class Layout:
    """The string every unit is described by, and the artifacts that read it.

    `sequences` is one string per unit, in `unit_keys` order; the orchestrator never reorders a
    unit's string away from its unit, so a barcode stays attached to its unit under any
    subsample.
    """

    unit_keys: tuple[str, ...]
    sequences: tuple[str, ...]
    fields: tuple[LevelField, ...]
    barcode: Barcode
    alphabet: str = ALPHABET
    notes: tuple[str, ...] = field(default=())

    @property
    def width(self) -> int:
        return len(self.sequences[0]) if self.sequences else 0

    @property
    def digest(self) -> str:
        return content_hash({"fields": [f.as_dict() for f in self.fields],
                             "barcode": self.barcode.as_dict(), "alphabet": self.alphabet,
                             "unit_keys": list(self.unit_keys),
                             "sequences": list(self.sequences)})

    @cached_property
    def _position_of(self) -> dict[str, int]:
        """Each unit key's position, built once.
        `codes_of` is called once per discovered candidate and rebuilding this map each time is
        linear in candidates times units; at 16,000 gene units that was the second largest cost
        in the run.
        """
        return {key: j for j, key in enumerate(self.unit_keys)}
    def field(self, name: str) -> LevelField:
        found = {f.name: f for f in self.fields}
        if name not in found:
            raise KeyError(f"no field {name!r}; fields: {sorted(found)}")
        return found[name]

    def codes_of(self, unit_keys: Sequence[str]) -> list[str]:
        """The barcodes of the named units, which is how a generator turns a member set into an
        artifact."""
        at, codes = self._position_of, self.all_codes
        return [codes[at[key]] for key in unit_keys]

    @cached_property
    def all_codes(self) -> tuple[str, ...]:
        """Every unit's barcode, in unit order, computed once.
        `code` walks the width in Python, and a discovery step asks for the codes of thousands of
        member sets; generating them per request was the largest single cost of a run over
        16,000 gene units.
        """
        return tuple(self.barcode.code(j) for j in range(len(self.unit_keys)))
    @cached_property
    def _key_of_code(self) -> dict[str, str]:
        """Each barcode back to its unit key, built once."""
        return {self.barcode.code(j): key for j, key in enumerate(self.unit_keys)}
    def keys_of(self, codes: Sequence[str]) -> frozenset[str]:
        """The unit keys a set of barcodes names, for comparing two candidates' member sets."""
        found = self._key_of_code
        return frozenset(found[c] for c in codes if c in found)
    def levels_of(self, name: str, sequences: Sequence[str] | None = None) -> np.ndarray:
        """A field's level per unit, read back out of the sequences the way the orchestrator
        reads it: through `score_artifact`, never from a remembered array."""
        values = score_artifact(self.field(name).artifact,
                               self.sequences if sequences is None else sequences, self.alphabet)
        return np.where(np.isnan(values), -1, values).astype(np.int64)

    def as_dict(self) -> dict[str, object]:
        return {"width": self.width, "alphabet": self.alphabet,
                "barcode": self.barcode.as_dict(),
                "fields": [f.as_dict() for f in self.fields], "notes": list(self.notes),
                "digest": self.digest}


def build(unit_keys: Sequence[str], values: Mapping[str, Sequence[object]],
          declared: Sequence[pre.Attribute] = pre.ATTRIBUTES,
          min_support: int = pre.MIN_SUPPORT) -> Layout:
    """The layout of the units described by `values` (attribute name -> one value per unit).

    An attribute that collapses to a single level is dropped with a recorded note rather than
    encoded as a zero-width field: it carries no grouping, and the orchestrator would drop its
    candidate as CONSTANT anyway, which would read as a result rather than as an absence.
    """
    keys = tuple(str(k) for k in unit_keys)
    barcode = Barcode(start=0, width=barcode_width(len(keys)))
    fields: list[LevelField] = []
    levels: list[np.ndarray] = []
    notes: list[str] = []
    at = barcode.end
    for attribute in declared:
        if attribute.name not in values:
            notes.append(f"{attribute.name}: no values supplied, not encoded")
            continue
        found = values[attribute.name]
        if len(found) != len(keys):
            raise EncodingError(f"{attribute.name}: {len(found)} values for {len(keys)} units")
        label, cuts, names, note = _levels_for(attribute, found, min_support)
        n_levels = int(label.max()) + 1 if len(label) else 0
        if n_levels < 2:
            notes.append(f"{attribute.name}: one level only after the support rule, not encoded")
            continue
        sizes = tuple(int((label == v).sum()) for v in range(n_levels))
        fields.append(LevelField(name=attribute.name, kind=attribute.kind, start=at,
                                 levels=n_levels, cut_points=cuts, level_labels=names,
                                 group_sizes=sizes, note=note))
        levels.append(label)
        at = fields[-1].end
    sequences = _sequences(keys, barcode, fields, levels)
    layout = Layout(unit_keys=keys, sequences=sequences, fields=tuple(fields), barcode=barcode,
                    notes=tuple(notes))
    _check(layout, levels)
    return layout


def _levels_for(attribute: pre.Attribute, found: Sequence[object], min_support: int
                ) -> tuple[np.ndarray, tuple[float, ...], tuple[str, ...], str]:
    if attribute.kind == "quantile":
        label, cuts = quantile_levels(np.asarray(found, dtype=np.float64), attribute.quantiles,
                                      min_support)
        names = tuple(f"q{j + 1}" for j in range(int(label.max()) + 1 if len(label) else 0))
        return label, cuts, names, ""
    if attribute.kind == "categorical":
        label, names = categorical_levels([str(v) for v in found], min_support)
        return label, (), names, "levels are unordered; their numbering carries no order"
    if attribute.kind == "binary":
        label = binary_levels(found)
        return label, (), ("false", "true"), ""
    raise EncodingError(f"{attribute.name}: unknown kind {attribute.kind!r}")


def _sequences(keys: Sequence[str], barcode: Barcode, fields: Sequence[LevelField],
               levels: Sequence[np.ndarray]) -> tuple[str, ...]:
    out = []
    for position in range(len(keys)):
        parts = [barcode.code(position)]
        parts += [f.encode(int(label[position])) for f, label in zip(fields, levels, strict=True)]
        out.append("".join(parts))
    return tuple(out)


def _check(layout: Layout, levels: Sequence[np.ndarray]) -> None:
    """Assert the guarantee the rest of the study depends on: every field's artifact is valid,
    and reading it back gives the levels the field was built from.

    This is cheap and it is the one failure that would be silent: a wrong offset still produces
    a number for every unit, and the run would rank candidates on that number without ever
    saying so.
    """
    for f, label in zip(layout.fields, levels, strict=True):
        problems = validate_artifact(f.artifact, layout.alphabet)
        if problems:
            raise EncodingError(f"{f.name}: {problems[0]}")
        back = layout.levels_of(f.name)
        if not np.array_equal(back, label):
            raise EncodingError(f"{f.name}: the field's artifact reads back levels that are not "
                                "the ones it was built from")
    if layout.sequences:
        seen = {s[layout.barcode.start:layout.barcode.end] for s in layout.sequences}
        if len(seen) != len(layout.sequences):
            raise EncodingError("two units share a barcode")
