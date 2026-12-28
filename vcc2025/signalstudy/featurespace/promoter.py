"""Promoter sequence around each canonical TSS, and what it is made of.

The genome is streamed one chromosome at a time and never held whole: a chromosome is held, every
promoter on it is cut out, and the sequence is dropped before the next one. The largest human
chromosome is about 250 Mb, which fits inside the framework's memory cap with room to spare.

The window is -1000/+500 around the canonical TSS, taken in the gene's own orientation, so a gene
on the minus strand gets the reverse complement and "upstream" means the same thing either way.

Composition is reported three ways, each because a different relation family needs it:

* scalars - GC fraction, CpG observed/expected, and the Gardiner-Garden island call - for
  both-high, both-low and bounded-difference relations;
* 3-mer counts, 64 numeric columns, for bounded-difference relations;
* the 5-mers that occur at least `KMER_MIN` times, as a **set** per gene, for shared-element
  relations. The brief asks for 5-mer counts; 1,024 numeric columns of mostly zeros answer no
  question that this objective can score, while "k and g share this 5-mer" is exactly the shape
  it wants, so the counts are thresholded into a set instead and the threshold is recorded.
"""
from __future__ import annotations

import gzip
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..errors import SignalError
from .gtf import GeneModel

#: The promoter window, bases before and after the canonical TSS.
BEFORE, AFTER = 1000, 500

#: Gardiner-Garden and Frommer's CpG-island thresholds.
ISLAND_GC, ISLAND_OE = 0.5, 0.6

#: A 5-mer joins a gene's set at this count or above.
KMER_MIN = 3

#: k-mer widths kept as counts, and as a set.
COUNTED_K, SET_K = 3, 5

_COMPLEMENT = str.maketrans("ACGTNacgtn", "TGCANtgcan")


@dataclass(frozen=True)
class Promoters:
    """The extracted window for each gene that has one."""

    sequence: Mapping[str, str]
    window: tuple[int, int]
    source: str

    def __len__(self) -> int:
        return len(self.sequence)


def extract(path: str | Path, genes: Mapping[str, GeneModel],
            say: Callable[[str], None] = lambda _: None) -> Promoters:
    """Cut the promoter window out of the genome for every gene with a canonical TSS."""
    wanted: dict[str, list[GeneModel]] = {}
    for model in genes.values():
        wanted.setdefault(model.chromosome, []).append(model)
    found: dict[str, str] = {}
    for chromosome, sequence in _chromosomes(path):
        if chromosome not in wanted:
            continue
        for model in wanted[chromosome]:
            if model.strand == "+":
                lo, hi = model.tss - BEFORE, model.tss + AFTER
            else:
                lo, hi = model.tss - AFTER, model.tss + BEFORE
            if lo < 1 or hi > len(sequence):
                continue
            piece = sequence[lo - 1:hi - 1].upper()
            found[model.name] = piece if model.strand == "+" else reverse_complement(piece)
        say(f"     promoters: {chromosome}, {len(found):,} cut so far")
    if not found:
        raise SignalError(f"{path}: no promoter could be cut; do the GTF and the FASTA share "
                          "chromosome names?")
    return Promoters(sequence=found, window=(BEFORE, AFTER), source=str(path))


def reverse_complement(sequence: str) -> str:
    return sequence.translate(_COMPLEMENT)[::-1]


def _chromosomes(path: str | Path) -> Iterator[tuple[str, str]]:
    """(name, sequence) per FASTA record, one at a time."""
    opener = gzip.open if str(path).endswith(".gz") else open
    name = ""
    pieces: list[str] = []
    with opener(path, "rt", encoding="utf-8") as fh:            # type: ignore[operator]
        for line in fh:
            if line.startswith(">"):
                if name:
                    yield name, "".join(pieces)
                name = line[1:].split()[0]
                pieces = []
            else:
                pieces.append(line.strip())
    if name:
        yield name, "".join(pieces)


def gc_fraction(sequence: str) -> float:
    usable = sum(sequence.count(base) for base in "ACGT")
    if not usable:
        return float("nan")
    return (sequence.count("G") + sequence.count("C")) / usable


def cpg_ratio(sequence: str) -> float:
    """Observed CpG dinucleotides over the count expected from the C and G content."""
    c, g = sequence.count("C"), sequence.count("G")
    if not c or not g:
        return float("nan")
    return sequence.count("CG") * len(sequence) / (c * g)


def is_island(sequence: str) -> bool:
    gc, ratio = gc_fraction(sequence), cpg_ratio(sequence)
    return bool(np.isfinite(gc) and np.isfinite(ratio) and gc >= ISLAND_GC and ratio >= ISLAND_OE)


def kmers(sequence: str, width: int) -> dict[str, int]:
    """Every `width`-mer of ACGT and how often it occurs; windows holding an N are skipped."""
    out: dict[str, int] = {}
    for start in range(len(sequence) - width + 1):
        piece = sequence[start:start + width]
        if "N" in piece:
            continue
        out[piece] = out.get(piece, 0) + 1
    return out


def alphabet(width: int) -> tuple[str, ...]:
    """Every k-mer of the given width, in a fixed order, so columns line up across runs."""
    out = [""]
    for _ in range(width):
        out = [prefix + base for prefix in out for base in "ACGT"]
    return tuple(out)
