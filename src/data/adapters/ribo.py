"""Layer 2: the Ribo-seq / TCP-seq adapter (footprints on 5' leaders).

A unit is the scored window of one transcript: the leader, the main start codon and
`cds_extension` nt after it. Position i is the nt index from the transcript's 5' end. Count
files hold footprint anchors (for example P-sites) in the same coordinates.

The feature rules reproduce the legacy `analysis/recoverability/features.py` (DA-03); the one
difference is `in_uorf`, legacy CATEGORICAL(1) with -1, here BINARY with 0, which gives the same
design-matrix column.
"""
from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from core import rng

from .. import featurekit as fk
from ..contracts import (Drop, FeatureSet, HypothesisDef, LongCounts, Manifest, ManifestError,
                         ReaderError, UnitRecord)
from . import base

BASES = {"A": 0, "C": 1, "G": 2, "T": 3}
START_CODONS = ("ATG", "TTG", "CTG", "GTG", "ACG", "AAG", "AGG", "ATA", "ATC", "ATT")
STOP_CODONS = ("TAA", "TAG", "TGA")
START_HALF = 2                     # a start codon at s marks positions s-2 .. s+2
AHEAD = (5, 20)                    # paired column 1: mean of p[i+5 .. i+20]
DG_AHEAD = 12                      # dG column 1: g[i + 12]
STRATUM_PROBS = (0.2, 0.4, 0.6, 0.8)
STRUCTURE_MODES = ("none", "file", "vienna")

PARAM_DEFAULTS: dict[str, Any] = {
    "min_leader": 20,
    "pos_max": 300,
    "cds_extension": 0,
    "exclude_groups": ("chrM", "chrY", "Mito"),
    "main_start_codons": ("ATG",),
    "stratum_width": 10,
    "structure": "none",
    "sw_half": 10,
    "gc_half": 20,
    "fold_window": 40,
}
ANALYSIS_DEFAULTS: dict[str, Any] = {
    "baseline_covariates": ("dist_aug", "dist_5p"),
    "strata": "dist",
    "n_folds": 5,
    "bin_widths": (1, 5, 10, 20),
    "min_total": 10,
    "prior_sd": 1.0,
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


# --- Features (per unit) -----------------------------------------------------------------------

def encode(seq: str) -> np.ndarray:
    """Base codes: A 0, C 1, G 2, T 3, anything else -1."""
    return np.array([BASES.get(c, -1) for c in seq], dtype=np.int64)


def positional(msi: int, L: int, params: Mapping[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    """(dist_aug, dist_5p): clip(msi - i, -(2 + E), pos_max) + 2 + E and min(i, pos_max)."""
    e, pos_max = int(params["cds_extension"]), int(params["pos_max"])
    i = np.arange(L)
    return np.clip(msi - i, -(2 + e), pos_max) + 2 + e, np.minimum(i, pos_max)


def nt1(seq: str, L: int) -> np.ndarray:
    return encode(seq)[:L]


def kmer(seq: str, L: int, k: int) -> np.ndarray:
    """Base-4 code of x[i - k//2 .. i + k//2]; -1 if the window leaves the sequence or holds a
    -1. Uses bases after the window."""
    x, h = encode(seq), k // 2
    out = np.full(max(len(x), L), -1, dtype=np.int64)
    if len(x) >= k:
        w = np.lib.stride_tricks.sliding_window_view(x, k)
        codes = w @ (4 ** np.arange(k - 1, -1, -1, dtype=np.int64))
        out[h:h + len(w)] = np.where((w >= 0).all(axis=1), codes, -1)
    return out[:L]


def sliding_window(seq: str, L: int, half: int) -> np.ndarray:
    """(L, 2 half + 1): column j (offset o = j - half) holds 4 j + x[i + o], or -1 outside the
    sequence or for an unknown base."""
    x = encode(seq)
    i = np.arange(L)[:, None]
    j = np.arange(2 * half + 1)[None, :]
    src = i + j - half
    ok = (src >= 0) & (src < len(x))
    b = np.where(ok, x[np.clip(src, 0, len(x) - 1)], -1)
    return np.where(b >= 0, 4 * j + b, -1).astype(np.int64)


def start_context(seq: str, msi: int, L: int) -> tuple[np.ndarray, ...]:
    """(start, m3, p4, kozak). For every start codon at s in 0..msi, positions s-2..s+2 get its
    level; for ATG also m3 = x[s-3], p4 = x[s+3] (when they exist) and kozak = 2 - ([m3 in
    {A, G}] + [p4 = G]) when both exist. Later starts overwrite earlier ones."""
    x = encode(seq)
    start, m3, p4, koz = (np.full(L, -1, dtype=np.int64) for _ in range(4))
    for s in range(0, min(msi + 1, len(seq) - 2)):
        codon = seq[s:s + 3]
        if codon not in START_CODONS:
            continue
        lo, hi = max(0, s - START_HALF), min(L, s + START_HALF + 1)
        if lo >= hi:
            continue
        start[lo:hi] = START_CODONS.index(codon)
        if codon == "ATG":
            a3 = int(x[s - 3]) if s >= 3 else -1
            a4 = int(x[s + 3]) if s + 3 < len(x) else -1
            if a3 >= 0:
                m3[lo:hi] = a3
            if a4 >= 0:
                p4[lo:hi] = a4
            if a3 >= 0 and a4 >= 0:
                koz[lo:hi] = 2 - (int(a3 in (0, 2)) + int(a4 == 2))
    return start, m3, p4, koz


def uorf(seq: str, msi: int, L: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(nuaug, in_uorf, raw uorf_geom (L x 2)) from the ATGs at j < msi and the first in-frame
    stop after each: nuaug = min(#ATGs with j + 3 <= i, 3); in_uorf = 1 from j + 3 up to the
    stop's end (to L without a stop); uorf_geom around j = (ln(1 + codons), ln(1 + gap))."""
    nu = np.zeros(L, dtype=np.int64)
    inside = np.zeros(L, dtype=np.int64)
    geom = np.zeros((L, 2), dtype=np.float64)
    for j in range(0, msi):
        if seq[j:j + 3] != "ATG":
            continue
        stop, k = None, j + 3
        while k + 3 <= len(seq):
            if seq[k:k + 3] in STOP_CODONS:
                stop = k
                break
            k += 3
        if j + 3 < L:
            nu[j + 3:] += 1
        end = stop + 3 if stop is not None else L
        inside[j + 3:min(end, L)] = 1
        lo, hi = max(0, j - START_HALF), min(L, j + START_HALF + 1)
        n_codons = (stop - j) // 3 if stop is not None else (len(seq) - j) // 3
        gap = msi - (stop + 3) if stop is not None and stop + 3 <= msi else 0
        geom[lo:hi, 0] = np.log1p(n_codons)
        geom[lo:hi, 1] = np.log1p(max(gap, 0))
    return np.minimum(nu, 3), inside, geom


def _window_mean(v: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    """mean of v[lo:hi] per entry (NaN where the window is empty)."""
    c = np.concatenate([[0.0], np.cumsum(v, dtype=np.float64)])
    n = hi - lo
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(n > 0, (c[hi] - c[lo]) / np.maximum(n, 1), np.nan)


def gc_local(seq: str, L: int, half: int) -> np.ndarray:
    """Fraction of G or C in seq[max(0, i - half) .. i + half]."""
    gc = np.isin(encode(seq), (1, 2)).astype(np.float64)
    i = np.arange(L)
    return _window_mean(gc, np.maximum(0, i - half), np.minimum(len(gc), i + half + 1))


def structure_columns(paired: Any, dG: Any, L: int) -> tuple[np.ndarray, np.ndarray]:
    """paired (L x 2) = (p[i], mean of p[i+5 .. i+20] within the sequence, NaN if empty);
    dG (L x 2) = (g[i], g[min(i + 12, n - 1)])."""
    p, g = np.asarray(paired, dtype=np.float64), np.asarray(dG, dtype=np.float64)
    n, i = len(p), np.arange(L)
    ahead = _window_mean(p, np.minimum(i + AHEAD[0], n), np.minimum(i + AHEAD[1] + 1, n))
    return (np.stack([p[:L], ahead], axis=1),
            np.stack([g[:L], g[np.minimum(i + DG_AHEAD, len(g) - 1)]], axis=1))


def strata(records: Sequence[UnitRecord], gc: Sequence[np.ndarray],
           params: Mapping[str, Any]) -> dict[str, list[np.ndarray]]:
    """dist = (clip(msi - i, -10, pos_max) // W + 20) * 1000 + min(i, pos_max) // W;
    dist_gc = dist * 10 + the quantile code (0.2, 0.4, 0.6, 0.8) of the local GC fraction."""
    w, pos_max = int(params["stratum_width"]), int(params["pos_max"])
    dist = []
    for r in records:
        i = np.arange(r.length)
        dist.append((np.clip(r.anchor - i, -10, pos_max) // w + 20) * 1000
                    + np.minimum(i, pos_max) // w)
    return {"dist": dist,
            "dist_gc": fk.combine_codes(dist, fk.quantile_codes(gc, STRATUM_PROBS), 10)}


def features(raw: RiboRaw, records: Sequence[UnitRecord],
             params: Mapping[str, Any]) -> FeatureSet:
    """Covariates dist_aug, dist_5p; hypotheses nt1, k3, k5, sw, start, m3, p4, kozak, nuaug,
    in_uorf, uorf_geom, and paired and dG unless structure is "none"; strata dist, dist_gc."""
    e, pos_max = int(params["cds_extension"]), int(params["pos_max"])
    sw_half, gc_half = int(params["sw_half"]), int(params["gc_half"])
    ids = [r.id for r in records]
    cols: dict[str, list] = {k: [] for k in (
        "dist_aug", "dist_5p", "nt1", "k3", "k5", "sw", "start", "m3", "p4", "kozak", "nuaug",
        "in_uorf", "uorf_geom", "gc", "paired", "dG")}
    for r in records:
        seq, msi, L = r.meta["seq"], int(r.meta["msi"]), int(r.length)
        da, d5 = positional(msi, L, params)
        cols["dist_aug"].append(da)
        cols["dist_5p"].append(d5)
        cols["nt1"].append(nt1(seq, L))
        cols["k3"].append(kmer(seq, L, 3))
        cols["k5"].append(kmer(seq, L, 5))
        cols["sw"].append(sliding_window(seq, L, sw_half))
        for name, v in zip(("start", "m3", "p4", "kozak"), start_context(seq, msi, L),
                           strict=True):
            cols[name].append(v)
        for name, v in zip(("nuaug", "in_uorf", "uorf_geom"), uorf(seq, msi, L), strict=True):
            cols[name].append(v)
        cols["gc"].append(gc_local(seq, L, gc_half))
        if params["structure"] != "none":
            paired, dg = structure_columns(*raw.structure[r.id], L)    # type: ignore[index]
            cols["paired"].append(paired)
            cols["dG"].append(dg)
    covariates = {"dist_aug": fk.categorical(cols["dist_aug"], pos_max + 3 + e, ids),
                  "dist_5p": fk.categorical(cols["dist_5p"], pos_max + 1, ids)}
    hypotheses = {
        "nt1": fk.categorical(cols["nt1"], 4, ids),
        "k3": fk.categorical(cols["k3"], 4 ** 3, ids),
        "k5": fk.categorical(cols["k5"], 4 ** 5, ids),
        "sw": fk.multi_categorical(cols["sw"], 4 * (2 * sw_half + 1), ids),
        "start": fk.categorical(cols["start"], len(START_CODONS), ids),
        "m3": fk.categorical(cols["m3"], 4, ids),
        "p4": fk.categorical(cols["p4"], 4, ids),
        "kozak": fk.categorical(cols["kozak"], 3, ids),
        "nuaug": fk.categorical(cols["nuaug"], 4, ids),
        "in_uorf": fk.binary(cols["in_uorf"], ids),
        "uorf_geom": fk.continuous(fk.scale_nonzero(cols["uorf_geom"]), ids),
    }
    if params["structure"] != "none":
        hypotheses["paired"] = fk.continuous(fk.standardize(cols["paired"])[0], ids)
        hypotheses["dG"] = fk.continuous(fk.standardize(cols["dG"])[0], ids)
    return FeatureSet(covariates=covariates, hypotheses=hypotheses,
                      strata=strata(records, cols["gc"], params))


# --- Catalog -----------------------------------------------------------------------------------

def _pattern_plant(name: str, components: Sequence[str]):
    """One standard normal value per level from derive(0, "plant", name, component), centred
    (sw: within each offset's 4 levels), scaled to a log-rate with population sd delta."""
    def plant(ds: Any, delta: float) -> dict[str, np.ndarray]:
        return {c: fk.pattern(ds.feature(c), delta, rng.derive(0, "plant", name, c),
                              group_size=4 if c == "sw" else None) for c in components}
    return plant


def _zeros_plus(components: Sequence[str], given: Mapping[str, Any]):
    """The listed components get the given coefficients (functions of delta); the rest 0."""
    def plant(ds: Any, delta: float) -> dict[str, np.ndarray]:
        out = {c: np.zeros(ds.feature(c).n_columns) for c in components}
        out.update({c: np.asarray(f(delta), dtype=np.float64) for c, f in given.items()})
        return out
    return plant


AUG = ("start", "m3", "p4", "kozak")
CATALOG: tuple[tuple[str, tuple, str, tuple, Any, str], ...] = (
    ("S1", ("nt1",), "dist", (), "pattern", "single nucleotide at the position"),
    ("S3", ("k3",), "dist", (), "pattern", "3-mer centred on the position"),
    ("S5", ("k5",), "dist", (), "pattern", "5-mer centred on the position"),
    ("SW", ("sw",), "dist", (), "pattern", "sliding sequence window"),
    ("AUG", AUG, "dist", (), {"kozak": lambda d: (d, 0.0, -d)}, "start codon context"),
    ("UORF", ("nuaug", "in_uorf", "uorf_geom"), "dist", AUG, {"in_uorf": lambda d: (d,)},
     "upstream ORFs beyond their start codons"),
    ("ST", ("paired", "dG"), "dist_gc", (), {"paired": lambda d: (0.0, d)}, "RNA structure"),
    ("ST_paired", ("paired",), "dist_gc", (), {"paired": lambda d: (0.0, d)}, "base pairing"),
    ("ST_dG", ("dG",), "dist_gc", (), {"dG": lambda d: (0.0, d)}, "local folding energy"),
)


def catalog(params: Mapping[str, Any], available: Any) -> list[HypothesisDef]:
    """The catalog entries whose components, extra baseline and stratum are all available."""
    have = set(available)
    out = []
    for name, comps, stratum, extra, plant, text in CATALOG:
        if not set(comps) <= have or not set(extra) <= have or stratum not in have:
            continue
        fn = _pattern_plant(name, comps) if plant == "pattern" else _zeros_plus(comps, plant)
        out.append(HypothesisDef(name=name, components=comps, stratum=stratum,
                                 extra_baseline=extra, plant=fn, description=text))
    return out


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

    def features(self, raw: RiboRaw, records: Sequence[UnitRecord],
                 params: Mapping[str, Any]) -> FeatureSet:
        return features(raw, records, params)

    def catalog(self, params: Mapping[str, Any], available: Any) -> list[HypothesisDef]:
        return catalog(params, available)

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
