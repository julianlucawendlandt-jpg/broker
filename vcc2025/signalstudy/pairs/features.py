"""Pair features built from annotation and from where genes sit in the genome.

Each feature marks, for every knockout, the measured genes that stand in some relation to the gene
that was knocked out. The relation is the hypothesis: *same protein complex*, *known regulatory
target*, *paralogue*, *neighbour on the chromosome*. Everything is binary, with explicit
thresholds appearing as separate features rather than as bands of one, so that "a paralogue at all"
and "a paralogue above 80 % identity" are ranked against each other instead of averaged together.

The symbols on both sides pass through the same Ensembl alias table the unit-level study uses.
"""
from __future__ import annotations

import gzip
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from ..annotations import SymbolMap, rows_of
from ..errors import SignalError

#: Fewest marked cells a feature needs before it is worth scoring. Kept deliberately low: the gain
#: is per *scored* read, not per marked read, so a small feature cannot inflate its way up the
#: table, and the pairing null tests whether what it did find is real. Filtering harder would
#: throw away most of the complexes and most of the gene sets, which is the opposite of
#: exhaustive - of 5,258 CORUM complexes only one survives a floor of 200.
MIN_MARKED = 5

#: Paralogue identity thresholds, as separate hypotheses.
PARALOG_BANDS = (0.0, 20.0, 50.0, 80.0)

#: Windows for "near the knocked-out gene on the chromosome", in bases.
CIS_WINDOWS = (100_000, 1_000_000, 10_000_000)

#: Shared-gene-set counts, as separate hypotheses.
SHARED_SET_BANDS = (1, 3, 10, 30)


@dataclass(frozen=True)
class PairFeature:
    """One pair-level hypothesis: which bins it marks in each unit, and what it means."""

    name: str
    family: str
    detail: str
    marked: tuple[np.ndarray, ...] = field(repr=False)

    @property
    def n_marked(self) -> int:
        return int(sum(len(rows) for rows in self.marked))

    @property
    def n_units_touched(self) -> int:
        return int(sum(1 for rows in self.marked if len(rows)))


@dataclass(frozen=True)
class Axes:
    """The two axes of the response matrix, canonicalised and indexed."""

    targets: tuple[str, ...]            # the knocked-out gene of each unit
    genes: tuple[str, ...]              # the measured gene of each bin
    symbols: SymbolMap

    @property
    def n_units(self) -> int:
        return len(self.targets)

    @property
    def n_bins(self) -> int:
        return len(self.genes)

    @classmethod
    def of(cls, targets: Sequence[str], genes: Sequence[str], symbols: SymbolMap) -> Axes:
        return cls(targets=tuple(symbols.of(t) for t in targets),
                   genes=tuple(symbols.of(g) for g in genes), symbols=symbols)

    def bins_of(self) -> dict[str, list[int]]:
        """Each measured gene's bin positions. A symbol can appear twice in a var index."""
        out: dict[str, list[int]] = {}
        for position, gene in enumerate(self.genes):
            out.setdefault(gene, []).append(position)
        return out

    def empty(self) -> list[list[int]]:
        return [[] for _ in range(self.n_units)]


def feature(name: str, family: str, detail: str,
            rows: Sequence[Sequence[int]]) -> PairFeature:
    return PairFeature(name=name, family=family, detail=detail,
                       marked=tuple(np.array(sorted(set(r)), dtype=np.int32) for r in rows))


def without_self(axes: Axes, made: PairFeature) -> PairFeature:
    """The same hypothesis with the knocked-out gene's own readout removed.

    Every relation here holds between a gene and itself: a gene is in its own complex, its own
    pathway, its own 100 kb window. Left in, each feature would carry a share of the on-target
    knockdown - the largest effect in the data by an order of magnitude - and would be ranked for
    it rather than for anything it says about *other* genes. Applied to everything but the
    reference feature, whose whole purpose is to measure that effect.
    """
    at = axes.bins_of()
    rows = []
    for unit, target in enumerate(axes.targets):
        own = set(at.get(target, ()))
        rows.append(np.array([b for b in made.marked[unit].tolist() if b not in own],
                             dtype=np.int32) if own else made.marked[unit])
    return PairFeature(name=made.name, family=made.family, detail=made.detail,
                       marked=tuple(rows))


def self_feature(axes: Axes) -> PairFeature:
    """The knocked-out gene's own readout: the on-target effect.

    This is nearly the definition of a successful knockdown rather than a discovery, and it is
    kept for the same reason `effect_magnitude` was kept in the unit-level study - as a scale
    reference, so every other gain can be read against the strongest interaction in the data.
    """
    at = axes.bins_of()
    rows = axes.empty()
    for unit, target in enumerate(axes.targets):
        rows[unit] = list(at.get(target, ()))
    return feature("self", "reference", "the knocked-out gene's own readout: the on-target "
                                       "effect, kept as a scale reference", rows)


def from_groups(axes: Axes, groups: Mapping[str, frozenset[str]], *, family: str, source: str,
                prefix: str, min_marked: int = MIN_MARKED) -> list[PairFeature]:
    """One feature per group: *the knockout and the measured gene are both in this group*.

    This is the exhaustive axis. For a library of 15,000 gene sets it asks 15,000 separate
    questions of the form "does knocking out a member of this pathway move the other members of
    it", each scored and ranked on its own rather than pooled into a summary.
    """
    at = axes.bins_of()
    out: list[PairFeature] = []
    for name, members in groups.items():
        inside = [unit for unit, target in enumerate(axes.targets) if target in members]
        if not inside:
            continue
        bins = [position for gene in members for position in at.get(gene, ())]
        if not bins:
            continue
        rows = axes.empty()
        for unit in inside:
            rows[unit] = bins
        made = feature(f"{prefix}:{name}", family,
                       f"both the knocked-out gene and the measured gene are in {name} "
                       f"({len(members)} genes, {len(inside)} of the knockouts) from {source}",
                       rows)
        if made.n_marked >= min_marked:
            out.append(made)
    return out


def from_edges(axes: Axes, edges: Mapping[str, frozenset[str]], *, name: str, family: str,
               detail: str) -> PairFeature:
    """One feature from a directed relation: the measured gene is related to *this* knockout."""
    at = axes.bins_of()
    rows = axes.empty()
    for unit, target in enumerate(axes.targets):
        rows[unit] = [position for gene in edges.get(target, ()) for position in at.get(gene, ())]
    return feature(name, family, detail, rows)


def paralog_features(axes: Axes, path: str | Path) -> list[PairFeature]:
    """*The measured gene is a paralogue of the knocked-out gene*, at several identity cut-offs.

    This is the cleanest pair hypothesis in the set, because paralogy is a property of the genome
    rather than of any cell line: if a knockout is buffered by a close twin, or if the twin is
    up-regulated to compensate, it should show here.
    """
    by_gene: dict[str, list[tuple[str, float]]] = {}
    for row in rows_of(path, delimiter="\t"):
        left = (row.get("external_gene_name") or "").strip()
        right = (row.get("hsapiens_paralog_associated_gene_name") or "").strip()
        if not left or not right:
            continue
        try:
            identity = float(row.get("hsapiens_paralog_perc_id") or 0.0)
        except ValueError:
            continue
        by_gene.setdefault(axes.symbols.of(left), []).append((axes.symbols.of(right), identity))
    at = axes.bins_of()
    out = []
    for cut in PARALOG_BANDS:
        rows = axes.empty()
        for unit, target in enumerate(axes.targets):
            rows[unit] = [position for gene, identity in by_gene.get(target, ())
                          if identity >= cut for position in at.get(gene, ())]
        made = feature(f"paralog_ge_{cut:g}", "paralogy",
                       f"the measured gene is a paralogue of the knocked-out gene with at least "
                       f"{cut:g} % identity, from {path}", rows)
        if made.n_marked >= 1:
            out.append(made)
    return out


def gene_positions(path: str | Path) -> dict[str, tuple[str, int]]:
    """Each gene's chromosome and start, from a GENCODE GTF."""
    out: dict[str, tuple[str, int]] = {}
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as fh:            # type: ignore[operator]
        for line in fh:
            if line.startswith("#"):
                continue
            parts = line.split("\t", 9)
            if len(parts) < 9 or parts[2] != "gene":
                continue
            marker = parts[8].find('gene_name "')
            if marker < 0:
                continue
            start = marker + len('gene_name "')
            name = parts[8][start:parts[8].find('"', start)]
            out.setdefault(name.upper(), (parts[0], int(parts[3])))
    if not out:
        raise SignalError(f"{path}: no gene features with a gene_name attribute")
    return out


def cis_features(axes: Axes, positions: Mapping[str, tuple[str, int]],
                 source: str) -> list[PairFeature]:
    """*The measured gene sits near the knocked-out gene on the chromosome*.

    A real cis effect - a knockout disturbing its neighbours - would show here, and so would an
    artefact of the reagent cutting a locus rather than silencing a transcript. The feature cannot
    tell those apart; it can only say whether position matters at all.
    """
    at = axes.bins_of()
    by_chromosome: dict[str, list[tuple[int, int]]] = {}
    for gene, bins in at.items():
        where = positions.get(gene.upper())
        if where is None:
            continue
        for position in bins:
            by_chromosome.setdefault(where[0], []).append((where[1], position))
    for rows in by_chromosome.values():
        rows.sort()
    out = []
    for window in (*CIS_WINDOWS, 0):
        rows = axes.empty()
        for unit, target in enumerate(axes.targets):
            where = positions.get(target.upper())
            if where is None:
                continue
            neighbours = by_chromosome.get(where[0], ())
            if window == 0:
                rows[unit] = [position for _, position in neighbours]
            else:
                rows[unit] = [position for start, position in neighbours
                              if abs(start - where[1]) <= window]
        label = "same_chromosome" if window == 0 else f"within_{window // 1000}kb"
        made = feature(label, "genome position",
                       ("the measured gene is on the same chromosome as the knocked-out gene"
                        if window == 0 else
                        f"the measured gene starts within {window // 1000} kb of the knocked-out "
                        f"gene") + f", from {source}", rows)
        if made.n_marked >= MIN_MARKED:
            out.append(made)
    return out


def shared_set_features(axes: Axes, groups: Mapping[str, frozenset[str]],
                        source: str) -> list[PairFeature]:
    """*The two genes share at least N annotated sets*, as a graded measure of relatedness.

    Where `from_groups` asks about one named pathway at a time, this pools the whole library into
    a single question about how much annotated biology two genes have in common.
    """
    sets_of: dict[str, set[int]] = {}
    for index, members in enumerate(groups.values()):
        for gene in members:
            sets_of.setdefault(gene, set()).add(index)
    at = axes.bins_of()
    out = []
    for cut in SHARED_SET_BANDS:
        rows = axes.empty()
        for unit, target in enumerate(axes.targets):
            mine = sets_of.get(target)
            if not mine:
                continue
            marked: list[int] = []
            for gene, bins in at.items():
                theirs = sets_of.get(gene)
                if theirs and len(mine & theirs) >= cut:
                    marked.extend(bins)
            rows[unit] = marked
        made = feature(f"shares_ge_{cut}_sets", "shared annotation",
                       f"the measured gene and the knocked-out gene appear together in at least "
                       f"{cut} annotated sets, from {source}", rows)
        if made.n_marked >= MIN_MARKED:
            out.append(made)
    return out
