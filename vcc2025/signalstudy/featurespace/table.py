"""The per-gene feature table: one row per measured gene, every column naming its source.

The 292 knockouts are a subset of the 18,080 measured genes, so one table serves both sides of
every pair.

**Nothing here may be computed from perturbed cells**, with one declared exception. Expression
comes from the control cells only, through Phase 0's basal statistics. Anything derived from the
response - cross-perturbation variance, effect magnitude, how many genes were called differentially
expressed - is the outcome, and a relation built on it is circular. That is the `effect_magnitude`
trap from the unit-level runs, one level down.

The exception is the three knockout-only columns the brief asks for - knockdown efficacy, cells
per perturbation, median depth - which are properties of how a perturbation was measured rather
than of the gene. They are listed in `RESPONSE_DERIVED` and every relation that touches one is
flagged in the output, so a survivor resting on them can never be mistaken for biology.
"""
from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from core.types import content_hash

from vcclib.tables import write_table

from ..annotations import SymbolMap, rows_of
from ..errors import SignalError
from . import promoter
from .gtf import GeneModel, Neighbourhood

#: Columns that come from perturbed cells. Kept because they describe the measurement rather than
#: the gene, flagged everywhere because they are one step from the outcome.
RESPONSE_DERIVED = frozenset({"knockdown_efficacy", "cells_per_perturbation", "median_depth"})

#: Paralogue identity thresholds for the family-size columns.
PARALOG_BANDS = (0.0, 20.0, 50.0, 80.0)


@dataclass
class FeatureTable:
    """Genes by features, in three kinds, because the generator treats them differently."""

    genes: tuple[str, ...]
    numeric: dict[str, np.ndarray] = field(default_factory=dict)
    categorical: dict[str, np.ndarray] = field(default_factory=dict)
    categories: dict[str, tuple[str, ...]] = field(default_factory=dict)
    sets: dict[str, tuple[frozenset[str], ...]] = field(default_factory=dict)
    provenance: dict[str, str] = field(default_factory=dict)

    @property
    def n_genes(self) -> int:
        return len(self.genes)

    @property
    def columns(self) -> tuple[str, ...]:
        return (*sorted(self.numeric), *sorted(self.categorical), *sorted(self.sets))

    @property
    def digest(self) -> str:
        """A hash of the whole table, so a run records exactly which features it scored."""
        pieces: list[object] = [list(self.genes)]
        for name in sorted(self.numeric):
            pieces.append([name, np.nan_to_num(self.numeric[name], nan=-1e30).tolist()])
        for name in sorted(self.categorical):
            pieces.append([name, self.categorical[name].tolist(), list(self.categories[name])])
        for name in sorted(self.sets):
            pieces.append([name, [sorted(s) for s in self.sets[name]]])
        return content_hash(pieces)[:16]

    def add_numeric(self, name: str, values: Sequence[float], source: str) -> None:
        self._check(name, len(values))
        self.numeric[name] = np.asarray(values, dtype=np.float64)
        self.provenance[name] = source

    def add_categorical(self, name: str, values: Sequence[str], source: str) -> None:
        self._check(name, len(values))
        levels = sorted({v for v in values if v})
        index = {level: position for position, level in enumerate(levels)}
        self.categorical[name] = np.asarray([index.get(v, -1) for v in values], dtype=np.int32)
        self.categories[name] = tuple(levels)
        self.provenance[name] = source

    def add_sets(self, name: str, values: Sequence[frozenset[str]], source: str) -> None:
        self._check(name, len(values))
        self.sets[name] = tuple(values)
        self.provenance[name] = source

    def _check(self, name: str, n: int) -> None:
        if n != self.n_genes:
            raise SignalError(f"column {name!r} has {n} values for {self.n_genes} genes")
        if name in self.provenance:
            raise SignalError(f"column {name!r} is already in the table")

    def coverage(self, name: str) -> float:
        """The share of genes with a value, which is what a missing source really costs."""
        if name in self.numeric:
            return float(np.isfinite(self.numeric[name]).mean())
        if name in self.categorical:
            return float((self.categorical[name] >= 0).mean())
        return float(np.mean([bool(s) for s in self.sets[name]]))

    def write(self, path: str | Path) -> Path:
        """`features.tsv`, plus a sidecar naming every column's source and coverage."""
        columns = ("gene", *self.columns)
        rows = []
        for position, gene in enumerate(self.genes):
            row: dict[str, object] = {"gene": gene}
            for name in sorted(self.numeric):
                value = self.numeric[name][position]
                row[name] = "" if not np.isfinite(value) else value
            for name in sorted(self.categorical):
                code = int(self.categorical[name][position])
                row[name] = "" if code < 0 else self.categories[name][code]
            for name in sorted(self.sets):
                row[name] = ";".join(sorted(self.sets[name][position]))
            rows.append(row)
        written = write_table(str(path), columns, rows, sort_by=("gene",))
        Path(str(path) + ".json").write_text(json.dumps({
            "digest": self.digest, "n_genes": self.n_genes,
            "columns": {name: {"source": self.provenance[name],
                               "coverage": round(self.coverage(name), 4),
                               "kind": ("numeric" if name in self.numeric else
                                        "categorical" if name in self.categorical else "set"),
                               "response_derived": name in RESPONSE_DERIVED}
                        for name in self.columns},
        }, indent=2, sort_keys=True), encoding="utf-8")
        return written


def from_gtf(genes: Sequence[str], models: Mapping[str, GeneModel], near: Neighbourhood,
             source: str) -> FeatureTable:
    """Position, structure, identity and neighbourhood."""
    table = FeatureTable(genes=tuple(genes))
    missing = GeneModel(name="", gene_id="", biotype="", chromosome="", start=0, end=0, strand="")
    found = [models.get(gene, missing) for gene in genes]
    present = [models.get(gene) is not None for gene in genes]

    def numeric(pick: Callable[[GeneModel], float]) -> list[float]:
        return [pick(m) if ok else float("nan") for m, ok in zip(found, present, strict=True)]

    def label(pick: Callable[[GeneModel], str]) -> list[str]:
        return [pick(m) if ok else "" for m, ok in zip(found, present, strict=True)]

    table.add_categorical("chromosome", label(lambda m: m.chromosome), source)
    table.add_categorical("arm", label(lambda m: m.arm), source)
    table.add_categorical("strand", label(lambda m: m.strand), source)
    table.add_categorical("biotype", label(lambda m: m.biotype), source)
    table.add_categorical("hgnc_id", label(lambda m: m.hgnc_id), source)
    table.add_categorical("ensembl_id", label(lambda m: m.gene_id), source)
    table.add_numeric("tss", numeric(lambda m: float(m.tss)), source)
    table.add_numeric("gene_start", numeric(lambda m: float(m.start)), source)
    table.add_numeric("gene_end", numeric(lambda m: float(m.end)), source)
    table.add_numeric("gene_length", numeric(lambda m: float(m.length)), source)
    table.add_numeric("n_exons", numeric(lambda m: float(m.n_exons)), source)
    table.add_numeric("n_transcripts", numeric(lambda m: float(m.n_transcripts)), source)
    table.add_numeric("transcript_length", numeric(lambda m: float(m.transcript_length)), source)
    table.add_numeric("cds_length", numeric(lambda m: float(m.cds_length)), source)
    table.add_numeric("utr5_length", numeric(lambda m: float(m.utr5_length)), source)
    table.add_numeric("utr3_length", numeric(lambda m: float(m.utr3_length)), source)
    table.add_categorical("nearest_upstream", [near.upstream.get(g, "") for g in genes], source)
    table.add_categorical("nearest_downstream", [near.downstream.get(g, "") for g in genes],
                          source)
    table.add_numeric("upstream_distance",
                      [near.upstream_distance.get(g, float("nan")) for g in genes], source)
    table.add_numeric("downstream_distance",
                      [near.downstream_distance.get(g, float("nan")) for g in genes], source)
    table.add_numeric("gene_density_1mb",
                      [float(near.density.get(g, float("nan"))) for g in genes], source)
    return table


def add_promoter(table: FeatureTable, found: promoter.Promoters) -> None:
    """Composition of the promoter window: scalars, 3-mer counts, and the frequent 5-mers."""
    source = f"{found.source} window -{found.window[0]}/+{found.window[1]}"
    pieces = [found.sequence.get(gene, "") for gene in table.genes]
    table.add_numeric("promoter_gc",
                      [promoter.gc_fraction(s) if s else float("nan") for s in pieces], source)
    table.add_numeric("promoter_cpg_oe",
                      [promoter.cpg_ratio(s) if s else float("nan") for s in pieces], source)
    table.add_categorical("promoter_cpg_island",
                          ["island" if s and promoter.is_island(s) else "none" if s else ""
                           for s in pieces], source)
    counted = [promoter.kmers(s, promoter.COUNTED_K) if s else {} for s in pieces]
    for word in promoter.alphabet(promoter.COUNTED_K):
        table.add_numeric(f"kmer3_{word}",
                          [float(c.get(word, 0)) if s else float("nan")
                           for c, s in zip(counted, pieces, strict=True)], source)
    table.add_sets("promoter_kmer5",
                   [frozenset(w for w, n in promoter.kmers(s, promoter.SET_K).items()
                              if n >= promoter.KMER_MIN) if s else frozenset()
                    for s in pieces],
                   f"{source}, 5-mers occurring at least {promoter.KMER_MIN} times")


def add_expression(table: FeatureTable, gene_names: Sequence[str], mean: np.ndarray,
                   dispersion: np.ndarray, detection: np.ndarray, n_cells: int,
                   source: str) -> None:
    """Basal expression, from the control cells only."""
    at = {str(name): position for position, name in enumerate(gene_names)}
    where = [at.get(gene) for gene in table.genes]
    note = f"{source}, {n_cells} control cells only"
    for name, values in (("basal_mean", mean), ("basal_dispersion", dispersion),
                         ("basal_detection", detection)):
        table.add_numeric(name, [float(values[i]) if i is not None else float("nan")
                                 for i in where], note)


def add_knockout_only(table: FeatureTable, rows: Mapping[str, Mapping[str, str]],
                      source: str) -> None:
    """The three knockout-only columns. Only the 292 knockouts have them; the rest are missing."""
    def pick(key: str) -> list[float]:
        out = []
        for gene in table.genes:
            row = rows.get(gene)
            try:
                out.append(float(row[key]) if row else float("nan"))
            except (TypeError, ValueError):
                out.append(float("nan"))
        return out
    note = f"{source} - DERIVED FROM PERTURBED CELLS, flagged in every relation that uses it"
    table.add_numeric("knockdown_efficacy", pick("knockdown_log2_fold_change"), note)
    table.add_numeric("cells_per_perturbation", pick("n_cells"), note)
    table.add_numeric("median_depth", pick("median_total_umi"), note)


def add_paralogy(table: FeatureTable, path: str | Path, symbols: SymbolMap) -> None:
    """Paralogue lists, the closest identity, and family size above each threshold."""
    families: dict[str, list[tuple[str, float]]] = {}
    for row in rows_of(path, delimiter="\t"):
        left = (row.get("external_gene_name") or "").strip()
        right = (row.get("hsapiens_paralog_associated_gene_name") or "").strip()
        if not left or not right:
            continue
        try:
            identity = float(row.get("hsapiens_paralog_perc_id") or 0.0)
        except ValueError:
            continue
        families.setdefault(symbols.of(left), []).append((symbols.of(right), identity))
    source = str(path)
    table.add_sets("paralogs", [frozenset(n for n, _ in families.get(g, ())) for g in table.genes],
                   source)
    table.add_numeric("paralog_max_identity",
                      [max((i for _, i in families.get(g, ())), default=float("nan"))
                       for g in table.genes], source)
    for cut in PARALOG_BANDS:
        table.add_numeric(f"paralog_family_ge_{cut:g}",
                          [float(sum(1 for _, i in families.get(g, ()) if i >= cut))
                           for g in table.genes], source)


def add_annotation(table: FeatureTable, complexes: Mapping[str, frozenset[str]],
                   factors: set[str], out_degree: Mapping[str, int],
                   in_degree: Mapping[str, int], sources: Mapping[str, str]) -> None:
    """Complex membership, transcription-factor status, and regulatory degree."""
    holds: dict[str, set[str]] = {}
    for name, members in complexes.items():
        for member in members:
            holds.setdefault(member, set()).add(name)
    table.add_sets("corum_complexes",
                   [frozenset(holds.get(g, ())) for g in table.genes], sources["corum"])
    table.add_numeric("corum_complex_count",
                      [float(len(holds.get(g, ()))) for g in table.genes], sources["corum"])
    table.add_categorical("transcription_factor",
                          ["tf" if g in factors else "not_tf" for g in table.genes],
                          sources["tf"])
    table.add_numeric("trrust_out_degree",
                      [float(out_degree.get(g, 0)) for g in table.genes], sources["trrust"])
    table.add_numeric("trrust_in_degree",
                      [float(in_degree.get(g, 0)) for g in table.genes], sources["trrust"])
