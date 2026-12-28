"""External gene annotation, turned into one value per unit.

This is the layer the study was missing. Everything the first two runs scored was derived from
the expression matrix itself, which is why the only attributes that cleared their permutation
null described how a perturbation was *measured* rather than what gene it knocked down. The
attributes here describe the gene.

Each source is read once per run, in `inputs`, never inside a discovery step. Symbols are
canonicalised through Ensembl's own symbol and synonym tables before anything is looked up,
because an unmatched symbol does not read as "unknown" downstream - it reads as "not a
transcription factor", "in no complex", "no paralog", which is a false negative that quietly
weakens the attribute it belongs to. One of the 145 perturbation targets (`TAZ`) and 511 of the
18,080 measured genes carry a symbol Ensembl 116 no longer uses, and the synonym table recovers
them.

Absence is a value, not a gap, and each loader documents which:

* a gene the transcription-factor census does not list is **not** a transcription factor
* a gene CORUM does not list is a subunit of **no** annotated complex
* a gene with no paralogue row has **no** paralogue, encoded as an identity of 0.0
* a gene TRRUST never names as a regulator has an out-degree of **0**

That reading is defensible for all four because each source aims to be exhaustive over the human
genome. It is not defensible for an essentiality score or an embedding, which is why those two
stay gated.
"""
from __future__ import annotations

import csv
import sys
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from .errors import SignalError

#: Where each source sits under the annotation root, as a glob. Exactly one file must match, so
#: that a run names the file it actually read rather than silently picking one of several.
SOURCES: Mapping[str, str] = {
    "symbols": "biomart/*gene_id_symbol*.tsv",
    "synonyms": "biomart/*synonym*.tsv",
    "tf_census": "tf/*.csv",
    "corum": "corum/*_clean.tsv",
    "paralogs": "biomart/*paralog*.tsv",
    "trrust": "trrust/*.tsv",
    "gene_sets": "genesets/*.gmt",
}

#: CSV fields in the paralogue export are long; the default limit rejects some rows outright.
_FIELD_LIMIT = 1 << 20


def resolve(root: str | Path, *, required: Sequence[str] = ()) -> dict[str, Path]:
    """Each source's path under `root`, by the globs in `SOURCES`.

    A source with no match is simply absent from the result, which is how a partial annotation
    directory stays usable; one named in `required` must be there. More than one match is an
    error either way, because a run that picked the second of two paralogue exports without
    saying so could not be reproduced.
    """
    base = Path(root)
    if not base.is_dir():
        raise SignalError(f"no annotation directory at {base}")
    found: dict[str, Path] = {}
    for name, pattern in SOURCES.items():
        matches = sorted(base.glob(pattern))
        if len(matches) > 1:
            raise SignalError(f"{name}: {len(matches)} files match {pattern!r} under {base}; "
                              f"leave one, or pass the path explicitly: "
                              f"{[m.name for m in matches]}")
        if matches:
            found[name] = matches[0]
        elif name in required:
            raise SignalError(f"{name}: nothing matches {pattern!r} under {base}")
    return found


@dataclass(frozen=True)
class SymbolMap:
    """Every alias a gene is known by, mapped to the symbol Ensembl 116 uses for it."""

    canonical: Mapping[str, str]
    source: str

    def __len__(self) -> int:
        return len(self.canonical)

    def of(self, symbol: str) -> str:
        """`symbol` under Ensembl's current name, or itself upper-cased when it is unknown."""
        key = symbol.strip().upper()
        return self.canonical.get(key, key)

    def pinned(self, measured: Iterable[str]) -> SymbolMap:
        """The same map, with any alias dropped that would merge two genes this dataset measures.

        The dataset's own gene index is the authority on identity. This one measures both `TAZ`
        and `WWTR1` as separate genes, and Ensembl lists `TAZ` only as a synonym of `WWTR1`,
        because tafazzin's current symbol is `TAFAZZIN`. Applying that alias silently merges a
        mitochondrial cardiolipin remodeller into a Hippo-pathway coactivator - and since the
        knockout `TAZ` is tafazzin, every annotation lookup for that unit would be asking about
        the wrong gene.

        Only genuine collisions are dropped. An alias whose target the dataset does not measure
        is harmless and still applied, so `MFSD10` -> `SLC75A1` keeps matching annotation written
        against the current symbol.
        """
        names = [str(m).strip() for m in measured]
        collapsed: dict[str, set[str]] = {}
        for name in names:
            collapsed.setdefault(self.of(name), set()).add(name)
        kept = dict(self.canonical)
        merged = {canon: group for canon, group in collapsed.items() if len(group) > 1}
        for group in merged.values():
            for name in group:
                kept[name.upper()] = name
        return SymbolMap(canonical=kept,
                         source=f"{self.source} (aliases merging {len(merged)} measured "
                                f"gene groups dropped)")

    @classmethod
    def empty(cls) -> SymbolMap:
        return cls(canonical={}, source="")

    @classmethod
    def load(cls, symbols: str | Path, synonyms: str | Path | None = None) -> SymbolMap:
        """Built from Ensembl's gene table, then its synonym table.

        The gene table is read first so that a current symbol always maps to itself: a synonym
        that collides with another gene's current symbol must not be allowed to rename it.
        """
        by_id: dict[str, str] = {}
        canonical: dict[str, str] = {}
        for row in rows_of(symbols, delimiter="\t"):
            name = (row.get("external_gene_name") or "").strip()
            gene_id = (row.get("ensembl_gene_id") or "").strip()
            if not name:
                continue
            canonical[name.upper()] = name
            if gene_id:
                by_id[gene_id] = name
            hgnc = (row.get("hgnc_symbol") or "").strip()
            if hgnc:
                canonical.setdefault(hgnc.upper(), name)
        source = str(symbols)
        if synonyms is not None:
            for row in rows_of(synonyms, delimiter="\t"):
                alias = (row.get("external_synonym") or "").strip().upper()
                name = by_id.get((row.get("ensembl_gene_id") or "").strip())
                if alias and name:
                    canonical.setdefault(alias, name)
            source = f"{symbols} + {synonyms}"
        return cls(canonical=canonical, source=source)


def transcription_factors(path: str | Path, symbols: SymbolMap) -> set[str]:
    """The canonical symbols the census marks as transcription factors.

    The census answers "is this protein a sequence-specific DNA-binding transcription factor",
    curated across many cell types at once. It says nothing about whether the factor is *active*
    in H1 embryonic stem cells, and that caveat travels with the attribute.
    """
    out: set[str] = set()
    for row in rows_of(path, delimiter=",", encoding="utf-8-sig"):
        if (row.get("Is TF?") or "").strip().lower() != "yes":
            continue
        name = (row.get("HGNC symbol") or "").strip()
        if name:
            out.add(symbols.of(name))
    if not out:
        raise SignalError(f"{path}: no rows marked 'Yes' under 'Is TF?'; this is not the "
                          f"transcription-factor census the loader expects")
    return out


def complex_counts(path: str | Path, symbols: SymbolMap) -> dict[str, int]:
    """How many annotated protein complexes each gene is a subunit of."""
    out: dict[str, int] = {}
    for row in rows_of(path, delimiter="\t"):
        for member in (row.get("subunits_gene_name") or "").split(";"):
            name = member.strip()
            if name:
                out[symbols.of(name)] = out.get(symbols.of(name), 0) + 1
    if not out:
        raise SignalError(f"{path}: no subunits found under 'subunits_gene_name'")
    return out


def max_paralog_identity(path: str | Path, symbols: SymbolMap) -> dict[str, float]:
    """Each gene's closest paralogue, as a percentage identity.

    The spec asks for "whether the target has a close paralog, and how close", and one number
    answers both: a gene with no paralogue row scores 0.0, which the quantile binning then keeps
    as its own level rather than mixing it into the lowest band of genes that do have one.
    """
    out: dict[str, float] = {}
    for row in rows_of(path, delimiter="\t"):
        name = (row.get("external_gene_name") or "").strip()
        if not name:
            continue
        try:
            identity = float(row.get("hsapiens_paralog_perc_id") or 0.0)
        except ValueError:
            continue
        key = symbols.of(name)
        if identity > out.get(key, 0.0):
            out[key] = identity
    if not out:
        raise SignalError(f"{path}: no 'hsapiens_paralog_perc_id' values found")
    return out


def out_degree(path: str | Path, symbols: SymbolMap) -> dict[str, int]:
    """How many distinct genes each regulator is recorded as regulating.

    TRRUST is a headerless `regulator, target, mode, pmid` table. Targets are counted distinctly,
    since one pair is often supported by several publications and the attribute is meant to
    measure the breadth of a regulator, not how well studied it is.

    The circularity the specification warns about applies here: regulatory networks are partly
    inferred from perturbation experiments of the kind being analysed. TRRUST is literature-
    curated rather than inferred, which softens that, but it does not remove it.
    """
    targets: dict[str, set[str]] = {}
    with _open(path) as fh:
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 2 or not parts[0].strip() or not parts[1].strip():
                continue
            targets.setdefault(symbols.of(parts[0]), set()).add(symbols.of(parts[1]))
    if not targets:
        raise SignalError(f"{path}: no regulator/target pairs found")
    return {key: len(found) for key, found in targets.items()}


@dataclass(frozen=True)
class Annotations:
    """One value per unit for each attribute whose source was supplied."""

    values: Mapping[str, Sequence[float]]
    sources: Mapping[str, str]
    notes: tuple[str, ...]

    def __len__(self) -> int:
        return len(self.values)

    @classmethod
    def empty(cls) -> Annotations:
        return cls(values={}, sources={}, notes=())

    def take(self, rows: Sequence[int]) -> Annotations:
        """The same annotation restricted to `rows` of the keys it was built over.

        The transposed mapping builds its values over every measured gene and then keeps only the
        genes with enough reads to be a unit. Without this the annotation would stay 18,080 long
        beside 16,038 units, and the two would be read off against each other position by
        position - a misalignment that no later check could see, because both are plain numbers.
        """
        return Annotations(
            values={name: [column[j] for j in rows] for name, column in self.values.items()},
            sources=self.sources,
            notes=(*self.notes, f"annotation restricted to the {len(rows)} units kept"))

    @classmethod
    def build(cls, keys: Sequence[str], paths: Mapping[str, Path],
              symbols: SymbolMap | None = None) -> Annotations:
        """Read every supplied source and reduce it to one value per unit key.

        Coverage is recorded per attribute as a note, because a near-empty attribute is the
        signature of a namespace mismatch and has to be visible in the run record rather than
        inferred from a flat ranking.
        """
        names = symbols or SymbolMap.empty()
        canonical = [names.of(key) for key in keys]
        unknown = sum(1 for key, name in zip(keys, canonical, strict=True)
                      if name == key.strip().upper() and key.strip().upper() not in names.canonical)
        values: dict[str, Sequence[float]] = {}
        sources: dict[str, str] = {}
        notes: list[str] = []
        if len(names):
            notes.append(f"symbols canonicalised through {names.source} "
                         f"({len(names)} aliases); {unknown} of {len(keys)} unit symbols are "
                         f"unknown to it and were used as given")
        if "tf_census" in paths:
            census = transcription_factors(paths["tf_census"], names)
            values["transcription_factor"] = [1.0 if n in census else 0.0 for n in canonical]
            sources["transcription_factor"] = str(paths["tf_census"])
            notes.append(f"transcription_factor: {len(census)} factors in the census, "
                         f"{int(sum(values['transcription_factor']))} of {len(keys)} units")
        if "corum" in paths:
            counts = complex_counts(paths["corum"], names)
            values["protein_complex"] = [float(counts.get(n, 0)) for n in canonical]
            sources["protein_complex"] = str(paths["corum"])
            notes.append(f"protein_complex: {len(counts)} genes in complexes, "
                         f"{sum(1 for v in values['protein_complex'] if v > 0)} of {len(keys)} "
                         f"units are a subunit of at least one")
        if "paralogs" in paths:
            identity = max_paralog_identity(paths["paralogs"], names)
            values["paralog_presence"] = [float(identity.get(n, 0.0)) for n in canonical]
            sources["paralog_presence"] = str(paths["paralogs"])
            notes.append(f"paralog_presence: {len(identity)} genes with a paralogue, "
                         f"{sum(1 for v in values['paralog_presence'] if v > 0)} of {len(keys)} "
                         f"units")
        if "trrust" in paths:
            degree = out_degree(paths["trrust"], names)
            values["regulatory_out_degree"] = [float(degree.get(n, 0)) for n in canonical]
            sources["regulatory_out_degree"] = str(paths["trrust"])
            notes.append(f"regulatory_out_degree: {len(degree)} regulators in the network, "
                         f"{sum(1 for v in values['regulatory_out_degree'] if v > 0)} of "
                         f"{len(keys)} units regulate at least one gene")
        return cls(values=values, sources=sources, notes=tuple(notes))


def _open(path: str | Path, encoding: str = "utf-8") -> TextIO:
    return Path(path).open("r", encoding=encoding, newline="")


def rows_of(path: str | Path, *, delimiter: str,
          encoding: str = "utf-8") -> Iterator[Mapping[str, str]]:
    """Each row of a delimited file as a mapping, with the field-size limit raised."""
    before = csv.field_size_limit()
    csv.field_size_limit(min(_FIELD_LIMIT, sys.maxsize))
    try:
        with _open(path, encoding) as fh:
            yield from csv.DictReader(fh, delimiter=delimiter)
    finally:
        csv.field_size_limit(before)
