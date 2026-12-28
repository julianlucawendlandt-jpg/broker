"""Gene models from a GENCODE GTF: position, structure and neighbourhood.

One pass over the file. Gene rows give position and biotype; transcript rows are counted and the
`Ensembl_canonical` one is singled out; the canonical transcript's exon, CDS and UTR rows give
structure. Neighbourhood is computed afterwards over **every** annotated gene, not only the
measured ones, because the nearest gene to a measured gene is whatever is actually there.
"""
from __future__ import annotations

import gzip
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from ..errors import SignalError

#: Centromere midpoints on GRCh38, to the nearest 100 kb, for the p/q arm call. Reference
#: constants from the UCSC cytoBand track (hg38, acen bands); they are not in the GTF.
CENTROMERE = {
    "chr1": 123_400_000, "chr2": 93_900_000, "chr3": 90_900_000, "chr4": 50_000_000,
    "chr5": 48_800_000, "chr6": 59_800_000, "chr7": 60_100_000, "chr8": 45_200_000,
    "chr9": 43_000_000, "chr10": 39_800_000, "chr11": 53_400_000, "chr12": 35_500_000,
    "chr13": 17_700_000, "chr14": 17_200_000, "chr15": 19_000_000, "chr16": 36_800_000,
    "chr17": 25_100_000, "chr18": 18_500_000, "chr19": 26_200_000, "chr20": 28_100_000,
    "chr21": 12_000_000, "chr22": 15_000_000, "chrX": 60_600_000, "chrY": 10_400_000,
}

#: Window for the local gene-density count.
NEIGHBOURHOOD = 1_000_000


@dataclass
class GeneModel:
    """One gene, as the GTF describes it."""

    name: str
    gene_id: str
    biotype: str
    chromosome: str
    start: int
    end: int
    strand: str
    hgnc_id: str = ""
    n_transcripts: int = 0
    canonical: str = ""
    exon_lengths: list[int] = field(default_factory=list)
    cds_length: int = 0
    utr5_length: int = 0
    utr3_length: int = 0

    @property
    def tss(self) -> int:
        return self.start if self.strand == "+" else self.end

    @property
    def length(self) -> int:
        return self.end - self.start + 1

    @property
    def n_exons(self) -> int:
        return len(self.exon_lengths)

    @property
    def transcript_length(self) -> int:
        return int(sum(self.exon_lengths))

    @property
    def arm(self) -> str:
        middle = CENTROMERE.get(self.chromosome)
        if middle is None:
            return ""
        return f"{self.chromosome}{'p' if self.tss < middle else 'q'}"


def _attribute(blob: str, key: str) -> str:
    marker = blob.find(f'{key} "')
    if marker < 0:
        return ""
    start = marker + len(key) + 2
    return blob[start:blob.find('"', start)]


def read(path: str | Path, say: Callable[[str], None] = lambda _: None) -> dict[str, GeneModel]:
    """Every gene in the file, keyed by gene name (first occurrence wins)."""
    genes: dict[str, GeneModel] = {}
    by_id: dict[str, GeneModel] = {}
    canonical_of: dict[str, str] = {}
    rows = 0
    for parts in _rows(path):
        kind, blob = parts[2], parts[8]
        gene_id = _attribute(blob, "gene_id")
        rows += 1
        if rows % 2_000_000 == 0:
            say(f"     gtf: {rows:,} rows, {len(genes):,} genes")
        if kind == "gene":
            name = _attribute(blob, "gene_name") or gene_id
            model = GeneModel(name=name, gene_id=gene_id,
                              biotype=_attribute(blob, "gene_type"), chromosome=parts[0],
                              start=int(parts[3]), end=int(parts[4]), strand=parts[6],
                              hgnc_id=_attribute(blob, "hgnc_id"))
            by_id[gene_id] = model
            genes.setdefault(name, model)
            continue
        model = by_id.get(gene_id)
        if model is None:
            continue
        if kind == "transcript":
            model.n_transcripts += 1
            if 'tag "Ensembl_canonical"' in blob:
                canonical_of[gene_id] = _attribute(blob, "transcript_id")
                model.canonical = canonical_of[gene_id]
            if not model.hgnc_id:
                model.hgnc_id = _attribute(blob, "hgnc_id")
            continue
        if kind not in ("exon", "CDS", "five_prime_UTR", "three_prime_UTR"):
            continue
        if _attribute(blob, "transcript_id") != canonical_of.get(gene_id, model.canonical):
            continue
        span = int(parts[4]) - int(parts[3]) + 1
        if kind == "exon":
            model.exon_lengths.append(span)
        elif kind == "CDS":
            model.cds_length += span
        elif kind == "five_prime_UTR":
            model.utr5_length += span
        else:
            model.utr3_length += span
    if not genes:
        raise SignalError(f"{path}: no gene records")
    say(f"     gtf: {rows:,} rows, {len(genes):,} genes, "
        f"{sum(1 for m in genes.values() if m.canonical):,} with a canonical transcript")
    return genes


def _rows(path: str | Path) -> Iterator[Sequence[str]]:
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as fh:            # type: ignore[operator]
        for line in fh:
            if line.startswith("#"):
                continue
            parts = line.split("\t", 9)
            if len(parts) >= 9:
                yield parts


@dataclass(frozen=True)
class Neighbourhood:
    """What sits next to each gene, over every annotated gene on its chromosome."""

    upstream: Mapping[str, str]
    downstream: Mapping[str, str]
    upstream_distance: Mapping[str, float]
    downstream_distance: Mapping[str, float]
    density: Mapping[str, int]


def neighbourhood(genes: Mapping[str, GeneModel],
                  window: int = NEIGHBOURHOOD) -> Neighbourhood:
    """Nearest gene on each side by TSS, and how many genes sit within `window`.

    Upstream and downstream are taken in the gene's own orientation, so "upstream" means the same
    thing for a gene on either strand.
    """
    by_chromosome: dict[str, list[tuple[int, str]]] = {}
    for model in genes.values():
        by_chromosome.setdefault(model.chromosome, []).append((model.tss, model.name))
    for rows in by_chromosome.values():
        rows.sort()
    up: dict[str, str] = {}
    down: dict[str, str] = {}
    up_d: dict[str, float] = {}
    down_d: dict[str, float] = {}
    density: dict[str, int] = {}
    for chromosome, rows in by_chromosome.items():
        positions = np.array([t for t, _ in rows])
        names = [n for _, n in rows]
        for index, (site, name) in enumerate(rows):
            before = (names[index - 1], site - positions[index - 1]) if index else ("", np.inf)
            after = ((names[index + 1], positions[index + 1] - site)
                     if index + 1 < len(rows) else ("", np.inf))
            forward = genes[name].strand == "+"
            lower, higher = (before, after) if forward else (after, before)
            up[name], up_d[name] = lower[0], float(lower[1])
            down[name], down_d[name] = higher[0], float(higher[1])
            lo = int(np.searchsorted(positions, site - window, side="left"))
            hi = int(np.searchsorted(positions, site + window, side="right"))
            density[name] = hi - lo - 1
        del chromosome
    return Neighbourhood(upstream=up, downstream=down, upstream_distance=up_d,
                         downstream_distance=down_d, density=density)
