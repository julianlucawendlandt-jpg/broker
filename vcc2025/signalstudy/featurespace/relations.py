"""Rules over *pairs* of gene feature vectors, and the markings they produce.

A feature vector is not a hypothesis. The pair objective scores any property of one gene alone at
exactly zero, so every rule here is a function of both the knocked-out gene's row and the measured
gene's row. Five families cover the useful space, plus conjunctions of up to three:

    shared_category      k and g hold the same value of a categorical column
    shared_element       their set-valued columns intersect
    bounded_difference   |value(k) - value(g)| falls in a given bin
    both_high / both_low both sit in the same tail of a numeric column
    directional          an asymmetric, mechanistic claim: g is a target of k, k's complex holds g

A rule is stored as a specification, not as a marking. Markings are recomputed when needed, which
keeps a conjunction from having to hold its parents' 5.3-million-cell arrays: at 4 MiB apiece a few
thousand of them would not fit, and recomputing one costs milliseconds.

Raw coordinates (`tss`, `gene_start`, `gene_end`) are deliberately **not** given to the
bounded-difference family. A difference of coordinates between two chromosomes is not a distance,
and reporting it as one would manufacture a relation out of an arithmetic accident. Genomic
proximity enters through the reference relations instead, which are restricted to one chromosome.
"""
from __future__ import annotations

import hashlib
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from core.types import content_hash

from .table import RESPONSE_DERIVED, FeatureTable

#: A relation must mark at least this share of the (knockout, gene) cells. Below it the null is
#: degenerate: six-gene sets reached 36,777x their pairing null in the earlier run while gaining
#: four thousand times less than the on-target effect.
SUPPORT_FLOOR = 0.0005

#: And at most this share. Above it a relation marks so much that it approaches the pooled
#: baseline and cannot gain - `same_chromosome` at 0.1x its null is the worked example.
SUPPORT_CEILING = 0.20

#: Quantile edges for the bounded-difference bins, taken from a sample of the pairwise
#: differences so the bins hold comparable numbers of pairs.
DIFFERENCE_QUANTILES = (0.0, 0.05, 0.2, 0.5, 0.8, 1.0)

#: Tail sizes for both-high and both-low.
TAILS = (0.1, 0.25)

#: Coordinates that must not become a "difference"; see the module docstring.
NOT_DIFFERENCED = frozenset({"tss", "gene_start", "gene_end"})

#: How deep a conjunction may go.
MAX_DEPTH = 3

#: A set column with at most this many distinct keys is marked through a membership matrix; one
#: with more falls back to concatenating index lists. See `Marker._element_masks`.
MASK_KEYS = 4096

#: Population count of every byte, for counting a packed marking's cells.
POPCOUNT = np.array([bin(value).count("1") for value in range(256)], dtype=np.int32)


@dataclass(frozen=True)
class Rule:
    """One hypothesis, as a specification that can be replayed into a marking."""

    family: str
    text: str
    columns: tuple[str, ...] = ()
    numbers: tuple[float, ...] = ()
    parts: tuple[Rule, ...] = ()
    #: What distinguishes two rules that a column and a number cannot tell apart - which gene set
    #: a reference relation names, which edge list a directional one reads. Empty for a generated
    #: rule, whose identity *is* its column and its bin, so that two phrasings of one generated
    #: rule still collide and only one of them is scored.
    key: str = ""

    @property
    def digest(self) -> str:
        return content_hash(self._shape())[:16]

    def _shape(self) -> Any:
        return [self.family, self.key, sorted(self.columns),
                [round(n, 10) for n in self.numbers],
                sorted(p._shape() for p in self.parts) if self.parts else []]

    @property
    def all_columns(self) -> tuple[str, ...]:
        out = set(self.columns)
        for part in self.parts:
            out |= set(part.all_columns)
        return tuple(sorted(out))

    @property
    def depth(self) -> int:
        return 1 if not self.parts else sum(p.depth for p in self.parts)

    @property
    def response_derived(self) -> bool:
        return bool(set(self.all_columns) & RESPONSE_DERIVED)


@dataclass(frozen=True)
class Axis:
    """The knockouts, as rows of the feature table."""

    units: tuple[str, ...]
    rows: tuple[int, ...]
    n_genes: int

    @property
    def n_units(self) -> int:
        return len(self.units)

    @property
    def n_cells(self) -> int:
        return self.n_units * self.n_genes

    @classmethod
    def of(cls, units: Sequence[str], table: FeatureTable) -> Axis:
        at = {gene: position for position, gene in enumerate(table.genes)}
        missing = [u for u in units if u not in at]
        if missing:
            raise KeyError(f"{len(missing)} knockouts are not rows of the feature table, first "
                           f"{missing[0]!r}")
        return cls(units=tuple(units), rows=tuple(at[u] for u in units), n_genes=table.n_genes)


class Marker:
    """Turns a rule into a marking, reusing per-column indexes and single markings across rules.

    The cache is what makes the conjunction search affordable. A conjunction is marked by marking
    its parts and intersecting, and the search draws thousands of combinations from the same few
    hundred parts, so without a cache each part is recomputed thousands of times. With one, the
    search runs in seconds instead of tens of minutes.

    Only *single* markings are cached, and only while they fit the budget: a conjunction is seen
    once, and caching the few relations that mark a fifth of 5.3 million cells would spend the
    whole budget on the three least informative rules in the set.
    """

    def __init__(self, table: FeatureTable, axis: Axis,
                 given: Mapping[str, Sequence[np.ndarray]] | None = None,
                 cache_bytes: int = 1 << 29, packed_bytes: int = 1 << 29) -> None:
        self.table = table
        self.axis = axis
        #: Markings built outside the generator - the reference relations and the directional
        #: ones, which come from edge lists rather than from a column - keyed by rule digest.
        self.given = dict(given or {})
        self._cache: dict[str, list[np.ndarray]] = {}
        self._cache_bytes = 0
        self._cache_budget = cache_bytes
        self._packed_bytes = 0
        self._packed_budget = packed_bytes
        self._by_value: dict[str, dict[int, np.ndarray]] = {}
        self._holders: dict[str, dict[str, np.ndarray]] = {}
        self._sorted: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        self._tails: dict[tuple[str, float, bool], np.ndarray] = {}
        self._masks: dict[str, tuple[dict[str, int], np.ndarray] | None] = {}
        self._packed: dict[str, np.ndarray] = {}

    def mark(self, rule: Rule) -> list[np.ndarray]:
        if rule.family in ("reference", "directional"):
            return [np.asarray(rows, dtype=np.int32) for rows in self.given[rule.digest]]
        if rule.digest in self._cache:
            return self._cache[rule.digest]
        marked = self._mark(rule)
        if not rule.parts and rule.family not in ("reference", "directional"):
            size = sum(rows.nbytes for rows in marked)
            if self._cache_bytes + size <= self._cache_budget:
                self._cache[rule.digest] = marked
                self._cache_bytes += size
        return marked

    def packed(self, rule: Rule) -> np.ndarray:
        """The marking as packed bits, `(n_units, ceil(n_genes / 8))` of uint8.

        This exists for the conjunction search, which asks one question of a hundred thousand
        candidate rules - how many cells would this mark? - and needs no indices to answer it.
        Intersecting index lists across 292 units costs tens of milliseconds a rule; ANDing two
        660 KiB bit matrices and counting the bits costs well under one, and the two agree
        exactly. Indices are built only for the few rules that pass.
        """
        if rule.digest in self._packed:
            return self._packed[rule.digest]
        if rule.parts:
            out = self.packed(rule.parts[0]).copy()
            for part in rule.parts[1:]:
                out &= self.packed(part)
            return out
        mask = np.zeros((self.axis.n_units, self.axis.n_genes), dtype=bool)
        for unit, rows in enumerate(self.mark(rule)):
            mask[unit, rows] = True
        found = np.packbits(mask, axis=1)
        if self._packed_bytes + found.nbytes <= self._packed_budget:
            self._packed[rule.digest] = found
            self._packed_bytes += found.nbytes
        return found

    def marked_cells(self, rule: Rule) -> int:
        """How many (knockout, gene) cells a rule marks, without materialising them."""
        return int(POPCOUNT[self.packed(rule)].sum())

    def _mark(self, rule: Rule) -> list[np.ndarray]:
        if rule.parts:
            # Through the bit matrices, not `intersect1d` over 292 index lists. The lists run to
            # hundreds of thousands of positions each and intersecting them cost a few hundred
            # milliseconds a conjunction, which is minutes across the generated set; unpacking the
            # AND of the parts' bits costs tens of milliseconds and gives the same positions.
            bits = np.unpackbits(self.packed(rule), axis=1)[:, :self.axis.n_genes]
            return [np.flatnonzero(row).astype(np.int32) for row in bits]
        return getattr(self, f"_{rule.family}")(rule)

    def _shared_category(self, rule: Rule) -> list[np.ndarray]:
        column = rule.columns[0]
        groups = self._category_groups(column)
        codes = self.table.categorical[column]
        empty = np.array([], dtype=np.int32)
        return [groups.get(int(codes[row]), empty) for row in self.axis.rows]

    def _shared_element(self, rule: Rule) -> list[np.ndarray]:
        column = rule.columns[0]
        values = self.table.sets[column]
        masks = self._element_masks(column)
        if masks is not None:
            keys, membership = masks
            out = []
            for row in self.axis.rows:
                picked = [keys[key] for key in values[row] if key in keys]
                if not picked:
                    out.append(np.array([], dtype=np.int32))
                    continue
                out.append(np.flatnonzero(
                    np.logical_or.reduce(membership[picked], axis=0)).astype(np.int32))
            return out
        holders = self._element_holders(column)
        out = []
        for row in self.axis.rows:
            mine = values[row]
            if not mine:
                out.append(np.array([], dtype=np.int32))
                continue
            pieces = [holders[key] for key in mine if key in holders]
            out.append(np.unique(np.concatenate(pieces)).astype(np.int32) if pieces
                       else np.array([], dtype=np.int32))
        return out

    def _bounded_difference(self, rule: Rule) -> list[np.ndarray]:
        column = rule.columns[0]
        lo, hi = rule.numbers
        order, values = self._sorted_column(column)
        out = []
        for row in self.axis.rows:
            mine = self.table.numeric[column][row]
            if not np.isfinite(mine):
                out.append(np.array([], dtype=np.int32))
                continue
            keep = []
            for left, right in ((mine - hi, mine - lo), (mine + lo, mine + hi)):
                start = int(np.searchsorted(values, left, side="left"))
                stop = int(np.searchsorted(values, right, side="right"))
                if stop > start:
                    keep.append(order[start:stop])
            out.append(np.unique(np.concatenate(keep)).astype(np.int32) if keep
                       else np.array([], dtype=np.int32))
        return out

    def _both_high(self, rule: Rule) -> list[np.ndarray]:
        return self._tail(rule, high=True)

    def _both_low(self, rule: Rule) -> list[np.ndarray]:
        return self._tail(rule, high=False)

    def _tail(self, rule: Rule, high: bool) -> list[np.ndarray]:
        column = rule.columns[0]
        share = rule.numbers[0]
        members = self._tail_members(column, share, high)
        inside = set(members.tolist())
        empty = np.array([], dtype=np.int32)
        return [members if row in inside else empty for row in self.axis.rows]

    def _category_groups(self, column: str) -> dict[int, np.ndarray]:
        if column not in self._by_value:
            codes = self.table.categorical[column]
            groups: dict[int, np.ndarray] = {}
            for code in np.unique(codes):
                if code >= 0:
                    groups[int(code)] = np.flatnonzero(codes == code).astype(np.int32)
            self._by_value[column] = groups
        return self._by_value[column]

    def _element_holders(self, column: str) -> dict[str, np.ndarray]:
        if column not in self._holders:
            building: dict[str, list[int]] = {}
            for position, values in enumerate(self.table.sets[column]):
                for key in values:
                    building.setdefault(key, []).append(position)
            self._holders[column] = {k: np.asarray(v, dtype=np.int32)
                                     for k, v in building.items()}
        return self._holders[column]

    def _element_masks(self, column: str) -> tuple[dict[str, int], np.ndarray] | None:
        """A (key, gene) membership matrix, when the column has few enough keys to hold one.

        Two set columns behave nothing alike. `paralogs` has one key per gene and a handful of
        members each, so a matrix would be 18,080 x 18,080 and the index-list path is the right
        one. `promoter_kmer5` has 1,024 keys and tens of thousands of members each, and the
        index-list path concatenates millions of positions per knockout - a single rule took
        minutes. Reducing 1,024 rows of a boolean matrix instead takes milliseconds.
        """
        if column in self._masks:
            return self._masks[column]
        keys = sorted({key for values in self.table.sets[column] for key in values})
        if len(keys) > MASK_KEYS:
            self._masks[column] = None
            return None
        index = {key: position for position, key in enumerate(keys)}
        membership = np.zeros((len(keys), len(self.table.genes)), dtype=bool)
        for position, values in enumerate(self.table.sets[column]):
            for key in values:
                membership[index[key], position] = True
        self._masks[column] = (index, membership)
        return self._masks[column]

    def _sorted_column(self, column: str) -> tuple[np.ndarray, np.ndarray]:
        if column not in self._sorted:
            values = self.table.numeric[column]
            keep = np.flatnonzero(np.isfinite(values)).astype(np.int32)
            order = keep[np.argsort(values[keep], kind="stable")]
            self._sorted[column] = (order, values[order])
        return self._sorted[column]

    def _tail_members(self, column: str, share: float, high: bool) -> np.ndarray:
        key = (column, share, high)
        if key not in self._tails:
            values = self.table.numeric[column]
            finite = values[np.isfinite(values)]
            if not len(finite):
                self._tails[key] = np.array([], dtype=np.int32)
            else:
                cut = np.quantile(finite, 1.0 - share if high else share)
                inside = (values >= cut) if high else (values <= cut)
                self._tails[key] = np.flatnonzero(inside & np.isfinite(values)).astype(np.int32)
        return self._tails[key]


def difference_bins(values: np.ndarray, rng: np.random.Generator,
                    sample: int = 20000) -> tuple[tuple[float, float], ...]:
    """Bin edges for |value(k) - value(g)|, from a sample of the pairwise differences."""
    finite = values[np.isfinite(values)]
    if len(finite) < 8:
        return ()
    size = min(sample, len(finite))
    left = rng.choice(finite, size, replace=True)
    right = rng.choice(finite, size, replace=True)
    gaps = np.abs(left - right)
    edges = np.unique(np.quantile(gaps, DIFFERENCE_QUANTILES))
    if len(edges) < 3:
        return ()
    return tuple((float(edges[i]), float(edges[i + 1])) for i in range(len(edges) - 1))


def generate(table: FeatureTable, rng: np.random.Generator) -> list[Rule]:
    """Every single rule the frozen specification allows, before support is checked."""
    out: list[Rule] = []
    for column in sorted(table.categorical):
        if len(table.categories[column]) < 2:
            continue
        out.append(Rule("shared_category", f"k and g share {column}", (column,)))
    for column in sorted(table.sets):
        out.append(Rule("shared_element", f"k and g share an element of {column}", (column,)))
    for column in sorted(table.numeric):
        # Only the *difference* family is withheld from a raw coordinate. "Both in the top decile
        # of TSS position" is still a pair question, just a dull one, and the generator does not
        # get to decide in advance which dull questions are allowed to fail.
        if column not in NOT_DIFFERENCED:
            for lo, hi in difference_bins(table.numeric[column], rng):
                out.append(Rule("bounded_difference",
                                f"|{column}(k) - {column}(g)| in [{lo:.4g}, {hi:.4g})",
                                (column,), (lo, hi)))
        for share in TAILS:
            out.append(Rule("both_high", f"k and g both in the top {share:.0%} of {column}",
                            (column,), (share,)))
            out.append(Rule("both_low", f"k and g both in the bottom {share:.0%} of {column}",
                            (column,), (share,)))
    return out


def conjunctions(kept: Sequence[Rule], marker: Marker, axis: Axis, rng: np.random.Generator,
                 depth: int = MAX_DEPTH, limit: int = 20000,
                 tries_per_rule: int = 8) -> Iterator[Rule]:
    """Conjunctions of rules that each passed support, drawn at random up to `depth` parts.

    Three things decide the shape of this search.

    *Support is checked on the conjunction, not on its parts*, because that is the hypothesis being
    tested. Two rules can each mark a healthy 5 % and their conjunction mark forty cells.

    *The budget is split by depth.* Five hundred rules make 130,000 pairs, so a single yield limit
    would be spent entirely on depth two and depth three would never be reached at all.

    *Combinations are drawn, not enumerated.* Taking them in order would conjoin the alphabetically
    first columns and nothing else - every survivor would involve `arm` and `basal_mean` because
    those came first, which is a property of the sort order rather than of the biology.

    The draw is seeded, so the set generated is fixed by the root seed and the frozen
    specification, not by how long the search was left to run.
    """
    seen: set[str] = set()
    per_level = max(limit // max(depth - 1, 1), 1)
    # Each rule's share of the marked cells, for the independence screen below.
    share = [marker.marked_cells(rule) / axis.n_cells for rule in kept]
    floor, ceiling = SUPPORT_FLOOR, SUPPORT_CEILING
    for level in range(2, depth + 1):
        if len(kept) < level:
            break
        made, tries = 0, 0
        allowed = per_level * tries_per_rule
        while made < per_level and tries < allowed:
            tries += 1
            picked = sorted(int(i) for i in rng.choice(len(kept), level, replace=False))
            parts = tuple(kept[i] for i in picked)
            columns = [c for part in parts for c in part.all_columns]
            if len(set(columns)) != len(columns):
                continue            # two rules over one column say the same thing twice
            # If the parts were independent the conjunction would mark the product of their
            # shares. That is only an estimate, so it is used to skip the hopeless cases and
            # never to accept one: everything past it is marked and measured exactly.
            estimate = 1.0
            for i in picked:
                estimate *= share[i]
            if estimate < floor / 8 or estimate > ceiling * 8:
                continue
            built = Rule("conjunction", " AND ".join(p.text for p in parts), (), (), parts)
            if built.digest in seen:
                continue
            seen.add(built.digest)
            cells = marker.marked_cells(built)
            if not (floor * axis.n_cells) <= cells <= (ceiling * axis.n_cells):
                continue
            yield built
            made += 1


def within_support(marked: Sequence[np.ndarray], axis: Axis) -> bool:
    total = sum(len(rows) for rows in marked)
    return (SUPPORT_FLOOR * axis.n_cells) <= total <= (SUPPORT_CEILING * axis.n_cells)


def knockouts_separated(marked: Sequence[np.ndarray]) -> int:
    """How many knockouts the rule's knockout-side component actually distinguishes.

    A relation leaning on the measured gene is tested across 18,080 values; one leaning on the
    knocked-out gene is tested on however many knockouts its condition picks out, which is
    sometimes fifteen. That count, not the number of marked cells, is what bounds the power of a
    knockout-side claim, so it is carried on every row and anything under 20 is flagged.
    """
    return int(sum(1 for rows in marked if len(rows)))


def distinct_markings(marked: Sequence[np.ndarray]) -> int:
    """How many different gene sets the knockout side induces."""
    return len({rows.tobytes() for rows in marked})


def marking_digest(marked: Sequence[np.ndarray]) -> str:
    """Identifies a marking, so exact duplicates are dropped before anything is scored.

    Hashed over the index bytes, not over `content_hash` of a list. A relation may mark a million
    cells, and turning those into a Python list of a million integers to hash them cost about half
    a second each - minutes across the generated set, for a digest that is only ever compared with
    other digests from the same run.
    """
    digest = hashlib.sha256()
    for rows in marked:
        digest.update(np.asarray(rows, dtype=np.int32).tobytes())
        digest.update(b"|")
    return digest.hexdigest()[:16]


@dataclass(frozen=True)
class Specification:
    """The frozen generator specification, hashed before any scoring begins."""

    columns: tuple[str, ...]
    families: tuple[str, ...]
    difference_quantiles: tuple[float, ...] = DIFFERENCE_QUANTILES
    tails: tuple[float, ...] = TAILS
    support: tuple[float, float] = (SUPPORT_FLOOR, SUPPORT_CEILING)
    max_depth: int = MAX_DEPTH
    not_differenced: tuple[str, ...] = tuple(sorted(NOT_DIFFERENCED))
    extra: Mapping[str, object] = field(default_factory=dict)

    @property
    def digest(self) -> str:
        return content_hash([list(self.columns), list(self.families),
                             list(self.difference_quantiles), list(self.tails),
                             list(self.support), self.max_depth,
                             list(self.not_differenced),
                             sorted((k, str(v)) for k, v in self.extra.items())])[:16]

    def freeze(self, path: str | Path) -> None:
        import json
        Path(path).write_text(json.dumps({
            "digest": self.digest, "columns": list(self.columns),
            "families": list(self.families),
            "difference_quantiles": list(self.difference_quantiles), "tails": list(self.tails),
            "support_floor": self.support[0], "support_ceiling": self.support[1],
            "max_depth": self.max_depth, "not_differenced": list(self.not_differenced),
            "extra": {k: str(v) for k, v in self.extra.items()},
        }, indent=2, sort_keys=True), encoding="utf-8")
