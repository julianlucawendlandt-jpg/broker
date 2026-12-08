"""Layer 2: the Ribo-seq / TCP-seq adapter (footprints on 5' leaders).

A unit is the scored window of one transcript: the leader, the main start codon and
`cds_extension` nt after it. Position i is the nt index from the transcript's 5' end. Count
files hold footprint anchors (for example P-sites) in the same coordinates.

The adapter only loads (separation spec 4): its features, strata and catalog are the feature
spec `ribo.default` (`data.features.presets.ribo`).
"""
from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from ..contracts import Drop, LongCounts, Manifest, ManifestError, ReaderError, UnitRecord
from . import base

STRUCTURE_MODES = ("none", "file", "vienna")

PARAM_DEFAULTS: dict[str, Any] = {
    "min_leader": 20,
    "pos_max": 300,
    "cds_extension": 0,
    "exclude_groups": ("chrM", "chrY", "Mito"),
    "main_start_codons": ("ATG",),
    "structure": "none",
    "fold_window": 40,
}
# The adapter's analysis defaults (separation spec 7.2); the feature-owned ones are the preset's.
ANALYSIS_DEFAULTS: dict[str, Any] = {
    "n_folds": 5,
    "bin_widths": (1, 5, 10, 20),
    "min_total": 10,
}


@dataclass(frozen=True)
class RiboRaw:
    annotation: Mapping            # id -> (chrom, msi)
    sequences: Mapping             # id -> sequence (upper case, T)
    structure: Mapping | None      # id -> (paired, local_dG), or None


# --- Reading -----------------------------------------------------------------------------------

def _rows(path: str, columns: Sequence[str]):
    """(line number, {column: text}) for every non-empty line after the header."""
    try:
        fh = open(path, encoding="utf-8")
    except OSError as err:
        raise ReaderError(path, None, f"cannot open: {err}") from None
    with fh:
        header = fh.readline().rstrip("\r\n").split("\t")
        missing = [c for c in columns if c not in header]
        if missing:
            raise ReaderError(path, 1, "missing column " + ", ".join(repr(c) for c in missing))
        idx = [header.index(c) for c in columns]
        for n, line in enumerate(fh, start=2):
            line = line.rstrip("\r\n")
            if not line.strip():
                continue
            fields = line.split("\t")
            if len(fields) < len(header):
                raise ReaderError(path, n, f"{len(fields)} fields, the header has {len(header)}")
            yield n, {c: fields[i].strip() for c, i in zip(columns, idx, strict=True)}


def _int(path: str, line: int, name: str, text: str, minimum: int | None = None) -> int:
    try:
        value = int(text)
    except ValueError:
        raise ReaderError(path, line, f"{name} {text!r} is not an integer") from None
    if minimum is not None and value < minimum:
        raise ReaderError(path, line, f"{name} {value} is negative")
    return value


def _float(path: str, line: int, name: str, text: str) -> float:
    try:
        return float(text)
    except ValueError:
        raise ReaderError(path, line, f"{name} {text!r} is not a number") from None


def read_annotation(path: str) -> dict[str, tuple[str, int]]:
    """TSV transcript_id, chrom, main_start -> {id: (chrom, msi)}."""
    out: dict[str, tuple[str, int]] = {}
    for n, row in _rows(path, ("transcript_id", "chrom", "main_start")):
        tid = row["transcript_id"]
        if tid in out:
            raise ReaderError(path, n, f"duplicate transcript_id {tid!r}")
        out[tid] = (row["chrom"], _int(path, n, "main_start", row["main_start"]))
    return out


def read_fasta(path: str) -> dict[str, str]:
    """{id: sequence}: upper case, U replaced by T; the id is the header up to the first
    whitespace."""
    out: dict[str, list[str]] = {}
    current = None
    try:
        fh = open(path, encoding="utf-8")
    except OSError as err:
        raise ReaderError(path, None, f"cannot open: {err}") from None
    with fh:
        for n, line in enumerate(fh, start=1):
            line = line.strip()
            if not line:
                continue
            if line.startswith(">"):
                parts = line[1:].split()
                if not parts:
                    raise ReaderError(path, n, "header without an id")
                current = parts[0]
                if current in out:
                    raise ReaderError(path, n, f"duplicate id {current!r}")
                out[current] = []
            elif current is None:
                raise ReaderError(path, n, "sequence before the first header")
            else:
                out[current].append(line)
    return {k: "".join(v).upper().replace("U", "T") for k, v in out.items()}


def read_counts(path: str, source: str | None = None) -> LongCounts:
    """TSV transcript_id, position, count -> LongCounts (source: the file's relpath)."""
    ids, pos, cnt, seen = [], [], [], set()
    for n, row in _rows(path, ("transcript_id", "position", "count")):
        p = _int(path, n, "position", row["position"], minimum=0)
        c = _int(path, n, "count", row["count"], minimum=0)
        key = (row["transcript_id"], p)
        if key in seen:
            raise ReaderError(path, n, f"repeated row for {key}")
        seen.add(key)
        ids.append(row["transcript_id"])
        pos.append(p)
        cnt.append(c)
    return LongCounts(source=source if source is not None else path, unit_ids=ids,
                      positions=np.array(pos, dtype=np.int64), counts=np.array(cnt, np.int64))


def read_structure(path: str) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """TSV transcript_id, position, paired, local_dG -> {id: (paired, local_dG)}; each
    transcript's positions must be exactly 0..n-1."""
    rows: dict[str, dict[int, tuple[float, float]]] = {}
    first_line: dict[str, int] = {}
    for n, row in _rows(path, ("transcript_id", "position", "paired", "local_dG")):
        tid = row["transcript_id"]
        p = _int(path, n, "position", row["position"], minimum=0)
        per = rows.setdefault(tid, {})
        first_line.setdefault(tid, n)
        if p in per:
            raise ReaderError(path, n, f"repeated position {p} of {tid!r}")
        per[p] = (_float(path, n, "paired", row["paired"]),
                  _float(path, n, "local_dG", row["local_dG"]))
    out = {}
    for tid, per in rows.items():
        if sorted(per) != list(range(len(per))):
            missing = sorted(set(range(max(per) + 1)) - set(per))
            raise ReaderError(path, first_line[tid], f"positions of {tid!r} are not 0..n-1 "
                              f"(missing {missing[:5]})")
        out[tid] = (np.array([per[i][0] for i in range(len(per))]),
                    np.array([per[i][1] for i in range(len(per))]))
    return out


def fold(seq: str, window: int) -> tuple[np.ndarray, np.ndarray]:
    """ViennaRNA tracks: paired = 1 where the MFE structure of the whole sequence pairs the
    base; local_dG = MFE of seq[i - window//2 .. i + window//2]."""
    import RNA
    rna = seq.upper().replace("T", "U")
    structure, _ = RNA.fold(rna)
    paired = np.array([0.0 if c == "." else 1.0 for c in structure])
    half, n = window // 2, len(rna)
    local = np.array([RNA.fold(rna[max(0, i - half):min(n, i + half + 1)])[1]
                      for i in range(n)], dtype=np.float64)
    return paired, local


def read(manifest: Manifest, params: Mapping[str, Any]) -> RiboRaw:
    """RiboRaw {annotation, sequences, structure or None}."""
    mode = params["structure"]
    problems = []
    if mode not in STRUCTURE_MODES:
        problems.append(f"param structure {mode!r} not in {STRUCTURE_MODES}")
    for role in ("table", "sequences") + (("structure",) if mode == "file" else ()):
        if role not in manifest.annotation:
            problems.append(f"[annotation] needs the role {role!r}")
    if problems:
        raise ManifestError(problems)
    annotation = read_annotation(manifest.annotation["table"].path)
    sequences = read_fasta(manifest.annotation["sequences"].path)
    structure = None
    if mode == "file":
        structure = read_structure(manifest.annotation["structure"].path)
    elif mode == "vienna":
        try:
            import RNA  # noqa: F401
        except ImportError:
            raise ManifestError(["structure 'vienna' needs ViennaRNA (import RNA), which is "
                                 "not installed"]) from None
        structure = {tid: fold(sequences[tid], int(params["fold_window"]))
                     for tid in sorted(annotation) if tid in sequences}
    return RiboRaw(annotation=annotation, sequences=sequences, structure=structure)


def count_tables(manifest: Manifest) -> list[tuple[str, str, LongCounts]]:
    """One (replicate, channel, LongCounts) per declared file."""
    return [(rep.id, f.channel, read_counts(f.path, source=f.relpath))
            for rep in manifest.replicates for f in rep.files]


# --- Units -------------------------------------------------------------------------------------

def window(msi: int, params: Mapping[str, Any]) -> int:
    """Scored length L = msi + 3 + cds_extension."""
    return int(msi) + 3 + int(params["cds_extension"])


def check_unit(uid: str, chrom: str, msi: int, seq: str | None, params: Mapping[str, Any],
               structure: Mapping | None) -> str | None:
    """The first failing drop reason, or None."""
    if seq is None:
        return "NO_SEQUENCE"
    if msi < 0 or seq[msi:msi + 3] not in tuple(params["main_start_codons"]):
        return "BAD_START"
    if msi < int(params["min_leader"]):
        return "SHORT_LEADER"
    if len(seq) < window(msi, params):
        return "SEQ_TOO_SHORT"
    if chrom in tuple(params["exclude_groups"]):
        return "EXCLUDED_GROUP"
    if params["structure"] != "none":
        tracks = (structure or {}).get(uid)
        if tracks is None or len(tracks[0]) != len(seq):
            return "NO_STRUCTURE"
    return None


def units(raw: RiboRaw, params: Mapping[str, Any]) -> tuple[list[UnitRecord], list[Drop]]:
    """Records sorted by id (group = chrom, length = L, anchor = msi, meta {seq, msi}), and the
    drops."""
    records, drops = [], []
    for uid in sorted(raw.annotation):
        chrom, msi = raw.annotation[uid]
        seq = raw.sequences.get(uid)
        reason = check_unit(uid, chrom, msi, seq, params, raw.structure)
        if reason is not None:
            drops.append(Drop(uid, reason))
        else:
            records.append(UnitRecord(id=uid, group=chrom, length=window(msi, params),
                                      anchor=int(msi), meta={"seq": seq, "msi": int(msi)}))
    return records, drops


# --- The adapter -------------------------------------------------------------------------------

class RiboAdapter:
    name = "ribo"
    version = "1.0.0"
    param_defaults = PARAM_DEFAULTS
    analysis_defaults = ANALYSIS_DEFAULTS

    def read(self, manifest: Manifest, params: Mapping[str, Any]) -> RiboRaw:
        return read(manifest, params)

    def units(self, raw: RiboRaw, params: Mapping[str, Any]):
        return units(raw, params)

    def count_tables(self, manifest: Manifest):
        return count_tables(manifest)

    def mechanistic(self, raw: RiboRaw, records: Sequence[UnitRecord]) -> dict:
        return {}


ADAPTER = base.register(RiboAdapter())


# --- Conformance fixture -----------------------------------------------------------------------

FIXTURE_SEQUENCES = {      # leader (msi = 24) + ATG + 9 nt
    "a1": "GGCTTACGCCATGAGTCCAGTAGCATGAAACCCGGG",
    "a2": "TTGACCGTATTCAAGGCTGGACCAATGGCATTTCCC",
    "b1": "CACGTTTATGCGGATTAGCCAGTGATGTCAGGTACC",
    "b2": "ATCCGGTTAACGCTGCATAGCGTAATGCCGTTAGAA",
    "c1": "GCATTTGCGATTACCGGGTATGCAATGGTTCGACGT",
    "c2": "CCTGAAGTCGATGCTTAACGTGCAATGAAGGCTTCA",
}


def conformance_fixture(folder: str) -> str:
    """Write a small valid Ribo-seq dataset (six transcripts on three chromosomes, two
    independent replicates, structure from a file) into `folder`; return the manifest path."""
    os.makedirs(folder, exist_ok=True)
    gen = np.random.default_rng(20261113)

    def write(name: str, lines: list[str]) -> None:
        with open(os.path.join(folder, name), "w", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(lines) + "\n")

    ids = sorted(FIXTURE_SEQUENCES)
    write("annotation.tsv", ["transcript_id\tchrom\tmain_start"]
          + [f"{t}\tchr{t[0]}\t24" for t in ids])
    write("transcripts.fa", [x for t in ids for x in (f">{t}", FIXTURE_SEQUENCES[t])])
    write("structure.tsv", ["transcript_id\tposition\tpaired\tlocal_dG"]
          + [f"{t}\t{i}\t{int(c in 'GC')}\t{-0.5 * i - 1}"
             for t in ids for i, c in enumerate(FIXTURE_SEQUENCES[t])])
    for rep in ("r1", "r2"):
        rows = ["transcript_id\tposition\tcount"]
        for t in ids:
            y = gen.multinomial(40, np.full(27, 1 / 27))
            rows += [f"{t}\t{i}\t{c}" for i, c in enumerate(y) if c]
        rows.append("unannotated\t0\t3")
        write(f"{rep}.tsv", rows)
    manifest = os.path.join(folder, "manifest.toml")
    write("manifest.toml", [
        "[dataset]", 'id = "ribo_conformance"', 'adapter = "ribo"', "",
        "[params]", "min_leader = 10", "pos_max = 30", "stratum_width = 5",
        'structure = "file"', "",
        "[annotation]", 'table = "annotation.tsv"', 'sequences = "transcripts.fa"',
        'structure = "structure.tsv"', "",
        "[[replicates]]", 'id = "R1"', 'kind = "INDEPENDENT"', 'files = [{ path = "r1.tsv" }]',
        "", "[[replicates]]", 'id = "R2"', 'kind = "INDEPENDENT"',
        'files = [{ path = "r2.tsv" }]'])
    return manifest
