"""The relations that must reproduce, and the directional ones built from edge lists.

Two kinds of rule cannot come out of the generator.

**Reference relations** are the run's calibration. `self` is the on-target knockdown and sets the
scale at 1.345e-4 nats per read; `within_100kb` is a known-good positive control that cleared both
nulls by a wide margin; the cholesterol and sterol sets were the strongest biology in the previous
run and replicated 18 of 18 when the data doubled. They are scored on every run, never dropped to
save time, and if any of them fails to reproduce the run is broken rather than interesting.

**Directional relations** are asymmetric and the only ones that encode a mechanism rather than a
similarity: g is a recorded target of k, g is a recorded regulator of k, k's complex holds g. They
come from edge lists, not from a column, so they are built here and handed to the marker.

One directional family the brief asks for is **absent, not skipped silently**: "k is a transcription
factor and g's promoter carries a motif matching k's binding family" needs position weight matrices,
and no motif library (JASPAR, HOCOMOCO) is on disk. The TRRUST edges are the recorded-target form of
the same claim and are scored; the motif form is reported as a declared gap with what it would need.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from .relations import Axis, Rule
from .table import FeatureTable

#: Genomic windows kept as reference relations, in bases.
CIS_WINDOWS = (100_000, 1_000_000)

#: A gene set counts as the cholesterol reference if its name holds one of these.
STEROL_WORDS = ("CHOLESTEROL", "STEROL", "MEVALONATE", "ISOPRENOID")

#: Motif scanning is specified but unavailable; this is what it would take.
MOTIF_GAP = ("directional motif relations need a position-weight-matrix library (JASPAR 2024 or "
             "HOCOMOCO v12) mapped to transcription-factor binding families; none is on disk, so "
             "the recorded-target form (TRRUST) stands in and the motif form is not scored")


@dataclass(frozen=True)
class Built:
    """A rule whose marking was computed outside the generator."""

    rule: Rule
    marked: tuple[np.ndarray, ...]


def _rows_for(genes: Sequence[str]) -> dict[str, list[int]]:
    out: dict[str, list[int]] = {}
    for position, gene in enumerate(genes):
        out.setdefault(gene, []).append(position)
    return out


def self_relation(table: FeatureTable, axis: Axis) -> Built:
    """Each knockout marks its own measured gene. The scale reference, and nothing else."""
    at = _rows_for(table.genes)
    marked = tuple(np.asarray(sorted(at.get(table.genes[row], ())), dtype=np.int32)
                   for row in axis.rows)
    return Built(Rule("reference", "g is k itself (on-target knockdown)", ("ensembl_id",),
                      key="self"), marked)


def cis_relations(table: FeatureTable, axis: Axis, source: str,
                  windows: Sequence[int] = CIS_WINDOWS) -> list[Built]:
    """The measured gene lies within `window` bases of the knocked-out gene, same chromosome."""
    chromosome = table.categorical["chromosome"]
    site = table.numeric["tss"]
    order_by_chromosome: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    for code in np.unique(chromosome):
        if code < 0:
            continue
        rows = np.flatnonzero((chromosome == code) & np.isfinite(site)).astype(np.int32)
        order = rows[np.argsort(site[rows], kind="stable")]
        order_by_chromosome[int(code)] = (order, site[order])
    out = []
    for window in windows:
        marked = []
        for row in axis.rows:
            code = int(chromosome[row])
            if code < 0 or code not in order_by_chromosome or not np.isfinite(site[row]):
                marked.append(np.array([], dtype=np.int32))
                continue
            order, values = order_by_chromosome[code]
            lo = int(np.searchsorted(values, site[row] - window, side="left"))
            hi = int(np.searchsorted(values, site[row] + window, side="right"))
            marked.append(order[lo:hi].astype(np.int32))
        label = f"{window // 1000}kb" if window < 1_000_000 else f"{window // 1_000_000}mb"
        out.append(Built(Rule("reference",
                              f"g lies within {label} of k on the same chromosome, from {source}",
                              ("chromosome", "tss"), (float(window),),
                              key=f"within_{label}"), tuple(marked)))
    return out


def sterol_relations(table: FeatureTable, axis: Axis, library: Mapping[str, frozenset[str]],
                     source: str, limit: int = 24) -> list[Built]:
    """The cholesterol and sterol gene sets: the previous run's strongest biology.

    A set marks its own members, for every knockout that is a member. That is the same shape the
    earlier run scored, so the numbers are comparable run to run.
    """
    at = _rows_for(table.genes)
    targets = [table.genes[row] for row in axis.rows]
    picked = sorted(name for name in library
                    if any(word in name.upper() for word in STEROL_WORDS))
    out = []
    for name in picked:
        members = library[name]
        if not any(target in members for target in targets):
            continue
        rows = np.asarray(sorted({b for member in members for b in at.get(member, ())}),
                          dtype=np.int32)
        empty = np.array([], dtype=np.int32)
        marked = tuple(rows if target in members else empty for target in targets)
        out.append(Built(Rule("reference", f"k and g are both in {name}, from {source}",
                              ("ensembl_id",), key=f"set:{name}"), marked))
        if len(out) >= limit:
            break
    return out


def directional_relations(table: FeatureTable, axis: Axis,
                          forward: Mapping[str, frozenset[str]],
                          backward: Mapping[str, frozenset[str]],
                          complexes: Mapping[str, frozenset[str]],
                          sources: Mapping[str, str]) -> list[Built]:
    """Asymmetric, mechanistic claims: g is a target of k, g regulates k, k's complex holds g."""
    at = _rows_for(table.genes)
    targets = [table.genes[row] for row in axis.rows]

    def mark(edges: Mapping[str, frozenset[str]]) -> tuple[np.ndarray, ...]:
        out = []
        for target in targets:
            partners = edges.get(target, frozenset())
            rows = sorted({b for partner in partners for b in at.get(partner, ())})
            out.append(np.asarray(rows, dtype=np.int32))
        return tuple(out)

    holds: dict[str, set[str]] = {}
    for name, members in complexes.items():
        for member in members:
            holds.setdefault(member, set()).add(name)

    def mark_complexes() -> tuple[np.ndarray, ...]:
        out = []
        for target in targets:
            partners = {m for name in holds.get(target, ()) for m in complexes[name]}
            rows = sorted({b for partner in partners for b in at.get(partner, ())})
            out.append(np.asarray(rows, dtype=np.int32))
        return tuple(out)

    return [
        Built(Rule("directional", f"g is a recorded target of k, from {sources['trrust']}",
                   ("trrust_out_degree",), key="trrust_target"), mark(forward)),
        Built(Rule("directional", f"g is a recorded regulator of k, from {sources['trrust']}",
                   ("trrust_in_degree",), key="trrust_regulator"), mark(backward)),
        Built(Rule("directional", f"a complex holding k also holds g, from {sources['corum']}",
                   ("corum_complexes",), key="corum_contains"), mark_complexes()),
    ]
