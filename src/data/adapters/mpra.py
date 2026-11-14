"""Layer 2: the polysome-profiling MPRA adapter (designed 5' leader libraries).

A unit is one leader sequence. Its positions are the polysome fractions in order of ribosome
load, so a unit's counts are the reads of its leader in fraction 0, 1, ..., P - 1, and the model
asks how a leader's reads are spread over the fractions given their total.

Count files are CSV, gzipped when the name ends in ".gz" (the GEO layout of GSE114002): an
unnamed index column, `utr` (the leader) and one column per fraction, named by digits ("00",
"01", ...); every other column is ignored. Fractions must be read counts, not normalised shares.

`fraction_map` aligns the files: one list per replicate (manifest order) giving the position of
each fraction column in file order; columns mapped to the same position are added. Empty means
column k is position k. Every replicate must map onto the same number of positions P.

Unit ids are a 64-bit hash of the leader (`leader_id`; the 50-nt sequence itself would make the
long count tables three times larger); `UnitRecord.meta["seq"]` holds the
leader. Groups are hash buckets of the leader, so cross-validation folds are random sets of
leaders. A leader is dropped when an independent replicate does not list it
(MISSING_REPLICATE), when it has fewer than `min_reads` reads in an independent replicate
(LOW_READS), or when more than `max_units` (> 0) leaders remain and its sampling hash is not
among the smallest `max_units` (SUBSAMPLED).

Features are properties of the whole leader crossed with the fraction: a property with c codes
is a feature with c x P columns, one per (code, fraction), so that it can move the leader's
reads between fractions. A property constant over the fractions would cancel in the model's
normaliser. The coding is "code * P + fraction"; -1 (no column) where the leader lacks the
property. Continuous properties are standardised over the kept leaders and give P columns, the
value in the column of the row's fraction.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from core import rng

from .. import featurekit as fk
from ..contracts import (Drop, FeatureSet, HypothesisDef, LongCounts, Manifest, ManifestError,
                         ReaderError, UnitRecord)
from ..featurekit import STOP_CODONS, encode
from . import base

LEADER_COLUMN = "utr"
KOZAK_WINDOW = 5                   # the bases at -5 .. -1 before the CDS start
ORF_CLASSES = ("uaug", "uorf", "uaug_oof", "uaug_if")
STRUCTURE_MODES = ("none", "vienna")
SHUFFLED_FROM = "uaug"             # the negative control permutes this property

PARAM_DEFAULTS: dict[str, Any] = {
    "fraction_map": (),
    "min_reads": 20,
    "max_units": 0,
    "n_groups": 20,
    "nt_window": 10,
    "structure": "none",
}
ANALYSIS_DEFAULTS: dict[str, Any] = {
    "baseline_covariates": ("fraction",),
    "strata": None,
    "n_folds": 5,
    "bin_widths": (1, 3),
    "min_total": 20,
    "prior_sd": 1.0,
}


@dataclass(frozen=True)
class MpraRaw:
    sequences: Mapping             # unit id -> leader (upper case, T)
    totals: Mapping                # replicate id -> {unit id: reads over the replicate's files}
    independent: tuple             # the INDEPENDENT replicate ids, manifest order
    n_positions: int


@dataclass(frozen=True)
class CountTable:
    """One count file after reading and aligning: one row per leader, one column per position."""
    replicate: str
    channel: str
    relpath: str
    unit_ids: tuple
    leaders: tuple
    counts: np.ndarray             # (leaders, P) int64


# --- Reading -----------------------------------------------------------------------------------

def leader_hash(purpose: str, seq: str) -> int:
    """64-bit BLAKE2b of the leader's UTF-8 bytes, personalised by `purpose` ("id", "group" or
    "sample"), little-endian. Not rng.stable_hash, whose JSON encoding of the keys makes it about
    five times slower."""
    digest = hashlib.blake2b(seq.encode("utf-8"), digest_size=8,
                             person=purpose.encode("ascii")).digest()
    return int.from_bytes(digest, "little")


def leader_id(seq: str) -> str:
    """The unit id of a leader: leader_hash("id", seq) as 16 hex digits."""
    return format(leader_hash("id", seq), "016x")


def _bad_counts(path: str, lines: Sequence[int], values: np.ndarray) -> ReaderError | None:
    """The error for the first row holding a non-integer or negative count, or None."""
    bad = ~np.isfinite(values) | (values != np.round(values)) | (values < 0)
    rows = np.flatnonzero(bad.any(axis=1))
    if not len(rows):
        return None
    r = int(rows[0])
    v = values[r][bad[r]][0]
    problem = "is negative" if np.isfinite(v) and v == np.round(v) else "is not an integer"
    return ReaderError(path, lines[r], f"count {float(v):g} {problem}")


def read_table(path: str) -> tuple[tuple[str, ...], list[str], np.ndarray]:
    """(fraction labels in file order, leaders, counts: one int64 row per leader and one column
    per fraction). Leaders are upper case with U as T. ReaderError (file and line) for a missing
    `utr` column, no fraction column, a wrong number of fields, an empty or repeated leader and
    a count that is not a non-negative integer."""
    opener = gzip.open if path.endswith(".gz") else open
    lines: list[int] = []
    leaders: list[str] = []
    rows: list[list[str]] = []
    try:
        with opener(path, "rt", encoding="utf-8", newline="") as fh:
            reader = csv.reader(fh)
            header = [c.strip() for c in next(reader, [])]
            if LEADER_COLUMN not in header:
                raise ReaderError(path, 1, f"missing column {LEADER_COLUMN!r}")
            fractions = [k for k, c in enumerate(header) if c.isdigit()]
            if not fractions:
                raise ReaderError(path, 1, "no fraction column (a column named by digits)")
            col = header.index(LEADER_COLUMN)
            seen: dict[str, int] = {}
            for n, row in enumerate(reader, start=2):
                if not any(f.strip() for f in row):
                    continue
                if len(row) != len(header):
                    raise ReaderError(path, n, f"{len(row)} fields, the header has "
                                      f"{len(header)}")
                seq = row[col].strip().upper().replace("U", "T")
                if not seq:
                    raise ReaderError(path, n, "empty leader")
                if seq in seen:
                    raise ReaderError(path, n, f"leader repeated from line {seen[seq]}")
                seen[seq] = n
                lines.append(n)
                leaders.append(seq)
                rows.append([row[k] for k in fractions])
    except (OSError, EOFError, UnicodeDecodeError, csv.Error) as err:
        raise ReaderError(path, None, f"cannot read: {err}") from None
    try:
        values = np.array(rows, dtype=np.float64).reshape(len(rows), len(fractions))
    except ValueError:
        for n, row in zip(lines, rows, strict=True):
            for text in row:
                try:
                    float(text)
                except ValueError:
                    raise ReaderError(path, n, f"count {text!r} is not a number") from None
        raise
    bad = _bad_counts(path, lines, values)
    if bad is not None:
        raise bad
    return tuple(header[k] for k in fractions), leaders, values.astype(np.int64)


def check_params(manifest: Manifest, params: Mapping[str, Any]) -> list[str]:
    """Every problem of the resolved parameters (empty if none)."""
    problems = []
    if params["structure"] not in STRUCTURE_MODES:
        problems.append(f"param structure {params['structure']!r} not in {STRUCTURE_MODES}")
    for name, low in (("min_reads", 0), ("max_units", 0), ("n_groups", 1), ("nt_window", 1)):
        if params[name] < low:
            problems.append(f"param {name} = {params[name]} is below {low}")
    fmap = params["fraction_map"]
    if fmap and len(fmap) != len(manifest.replicates):
        problems.append(f"param fraction_map has {len(fmap)} lists for "
                        f"{len(manifest.replicates)} replicates")
    for k, positions in enumerate(fmap):
        if not (isinstance(positions, list | tuple) and positions and all(
                isinstance(p, int) and not isinstance(p, bool) and p >= 0 for p in positions)):
            problems.append(f"param fraction_map[{k}] is not a non-empty list of integers >= 0")
    return problems


def _positions(params: Mapping[str, Any], k: int, n_columns: int, path: str) -> np.ndarray:
    """The position of every fraction column of a file of the k-th replicate."""
    fmap = params["fraction_map"]
    if not fmap:
        return np.arange(n_columns)
    positions = np.asarray(fmap[k], dtype=np.int64)
    if len(positions) != n_columns:
        raise ReaderError(path, 1, f"{n_columns} fraction columns, fraction_map[{k}] has "
                          f"{len(positions)} entries")
    return positions


def count_tables_of(manifest: Manifest, params: Mapping[str, Any]) -> list[CountTable]:
    """Every declared file read and aligned to positions (manifest order). ReaderError if two
    different leaders share an id; ManifestError if the files map onto different numbers of
    positions."""
    out: list[CountTable] = []
    owner: dict[str, str] = {}
    for k, rep in enumerate(manifest.replicates):
        for f in rep.files:
            labels, leaders, values = read_table(f.path)
            positions = _positions(params, k, len(labels), f.path)
            ids = tuple(leader_id(s) for s in leaders)
            for uid, seq in zip(ids, leaders, strict=True):
                if owner.setdefault(uid, seq) != seq:
                    raise ReaderError(f.path, None, f"leaders {owner[uid]!r} and {seq!r} share "
                                      f"the id {uid}")
            aligned = values @ np.eye(int(positions.max()) + 1, dtype=np.int64)[positions]
            out.append(CountTable(replicate=rep.id, channel=f.channel, relpath=f.relpath,
                                  unit_ids=ids, leaders=tuple(leaders), counts=aligned))
    widths = {t.relpath: t.counts.shape[1] for t in out}
    if len(set(widths.values())) > 1:
        raise ManifestError(["the count files map onto different numbers of positions ("
                             + ", ".join(f"{p}: {n}" for p, n in widths.items())
                             + "); set param fraction_map"])
    return out


def read(manifest: Manifest, params: Mapping[str, Any]) -> MpraRaw:
    """MpraRaw {sequences, totals, independent, n_positions} from the count files themselves
    (they hold the leaders); `count_tables` reads them again for the counts."""
    problems = check_params(manifest, params)
    if params["structure"] == "vienna":
        try:
            import RNA  # noqa: F401
        except ImportError:
            problems.append("structure 'vienna' needs ViennaRNA (import RNA), which is not "
                            "installed")
    if problems:
        raise ManifestError(problems)
    tables = count_tables_of(manifest, params)
    sequences: dict[str, str] = {}
    totals: dict[str, dict[str, int]] = {rep.id: {} for rep in manifest.replicates}
    for t in tables:
        sequences.update(zip(t.unit_ids, t.leaders, strict=True))
        per = totals[t.replicate]
        for uid, total in zip(t.unit_ids, t.counts.sum(axis=1).tolist(), strict=True):
            per[uid] = per.get(uid, 0) + int(total)
    return MpraRaw(sequences=sequences, totals=totals,
                   independent=tuple(r.id for r in manifest.replicates
                                     if r.kind == "INDEPENDENT"),
                   n_positions=int(tables[0].counts.shape[1]))


def count_tables(manifest: Manifest) -> list[tuple[str, str, LongCounts]]:
    """One (replicate, channel, LongCounts) per declared file, without zero cells. The
    parameters are the manifest's over the defaults (`assemble.build` has validated them)."""
    out = []
    for t in count_tables_of(manifest, {**PARAM_DEFAULTS, **manifest.params}):
        rows, positions = np.nonzero(t.counts)
        out.append((t.replicate, t.channel, LongCounts(
            source=t.relpath, unit_ids=np.asarray(t.unit_ids, dtype=str)[rows],
            positions=positions, counts=t.counts[rows, positions])))
    return out


# --- Units -------------------------------------------------------------------------------------

def group_of(seq: str, n_groups: int) -> str:
    """"g" + the bucket leader_hash("group", seq) mod n_groups, zero-padded."""
    width = len(str(n_groups - 1))
    return f"g{leader_hash('group', seq) % n_groups:0{width}d}"


def units(raw: MpraRaw, params: Mapping[str, Any]) -> tuple[list[UnitRecord], list[Drop]]:
    """Records sorted by id (group = hash bucket, length = P, anchor 0, meta {seq}) and the
    drops: MISSING_REPLICATE, then LOW_READS, then SUBSAMPLED (the leaders whose
    leader_hash("sample", seq) is not among the max_units smallest)."""
    min_reads, max_units = int(params["min_reads"]), int(params["max_units"])
    drops, candidates = [], []
    for uid in sorted(raw.sequences):
        reads = [raw.totals[r].get(uid) for r in raw.independent]
        if any(n is None for n in reads):
            drops.append(Drop(uid, "MISSING_REPLICATE"))
        elif min(reads) < min_reads:
            drops.append(Drop(uid, "LOW_READS"))
        else:
            candidates.append(uid)
    keep = set(candidates)
    if 0 < max_units < len(candidates):
        order = sorted(candidates, key=lambda u: leader_hash("sample", raw.sequences[u]))
        keep = set(order[:max_units])
    records = []
    for uid in candidates:
        if uid not in keep:
            drops.append(Drop(uid, "SUBSAMPLED"))
            continue
        seq = raw.sequences[uid]
        records.append(UnitRecord(id=uid, group=group_of(seq, int(params["n_groups"])),
                                  length=raw.n_positions, anchor=0, meta={"seq": seq}))
    return records, drops


# --- Features (per leader, crossed with the fraction) ------------------------------------------

def orf_classes(seq: str) -> dict[str, bool]:
    """Which kinds of upstream ATG the leader holds (the CDS starts right after it): uaug any
    ATG; uorf an ATG with an in-frame stop inside the leader; uaug_oof / uaug_if an ATG without
    one, out of / in frame with the CDS."""
    out = dict.fromkeys(ORF_CLASSES, False)
    n = len(seq)
    for j in range(n - 2):
        if seq[j:j + 3] != "ATG":
            continue
        out["uaug"] = True
        if any(seq[k:k + 3] in STOP_CODONS for k in range(j + 3, n - 2, 3)):
            out["uorf"] = True
        else:
            out["uaug_if" if (n - j) % 3 == 0 else "uaug_oof"] = True
    return out


def window_codes(seq: str, width: int) -> np.ndarray:
    """Codes of the last `width` bases: 4 j + base for the j-th of them, -1 for an unknown base
    or where the leader is shorter than the window."""
    x = encode(seq)[-width:]
    x = np.concatenate([np.full(width - len(x), -1, dtype=np.int64), x])
    return np.where(x >= 0, 4 * np.arange(width) + x, -1)


def crossed(codes: Sequence[np.ndarray], n_codes: int, n_positions: int,
            unit_ids: Sequence[str]) -> Any:
    """The leader codes (one array of m codes per unit) crossed with the fraction: level
    code * P + fraction, -1 for a code of -1. CATEGORICAL for m = 1, else MULTI_CATEGORICAL
    with (P, m) values."""
    f = np.arange(n_positions)[:, None]
    values = [np.where(np.asarray(c)[None, :] >= 0, np.asarray(c)[None, :] * n_positions + f, -1)
              for c in codes]
    levels = n_codes * n_positions
    if values and values[0].shape[1] == 1:
        return fk.categorical([v[:, 0] for v in values], levels, unit_ids)
    return fk.multi_categorical(values, levels, unit_ids)


def by_fraction(values: Sequence[float], n_positions: int, unit_ids: Sequence[str]) -> Any:
    """A continuous leader property, standardised over the units, as CONTINUOUS(P): row f holds
    the value in column f."""
    z = fk.standardize([np.asarray(values, dtype=np.float64)])[0][0]
    return fk.continuous([v * np.eye(n_positions) for v in z], unit_ids)


def gc_fraction(seq: str) -> float:
    return float(np.isin(encode(seq), (1, 2)).mean()) if seq else 0.0


def mfe(seq: str) -> float:
    """Minimum free energy (kcal/mol) of the leader folded alone (ViennaRNA)."""
    import RNA
    return float(RNA.fold(seq.replace("T", "U"))[1])


def features(raw: MpraRaw, records: Sequence[UnitRecord],
             params: Mapping[str, Any]) -> FeatureSet:
    """Covariate fraction; hypotheses uaug, uorf, uaug_oof, uaug_if, shuffled, kozak, nt, gc,
    and mfe unless structure is "none"; no strata."""
    P, ids = raw.n_positions, [r.id for r in records]
    seqs = [r.meta["seq"] for r in records]
    classes = [orf_classes(s) for s in seqs]
    flags = {c: np.array([k[c] for k in classes], dtype=bool) for c in ORF_CLASSES}
    flags["shuffled"] = rng.derive(0, "mpra", "shuffled").permutation(flags[SHUFFLED_FROM])

    def flag_codes(v: np.ndarray) -> list[np.ndarray]:
        return [np.array([0 if x else -1]) for x in v]

    width = int(params["nt_window"])
    hypotheses = {name: crossed(flag_codes(v), 1, P, ids) for name, v in flags.items()}
    hypotheses["kozak"] = crossed([window_codes(s, KOZAK_WINDOW) for s in seqs],
                                  4 * KOZAK_WINDOW, P, ids)
    hypotheses["nt"] = crossed([window_codes(s, width) for s in seqs], 4 * width, P, ids)
    hypotheses["gc"] = by_fraction([gc_fraction(s) for s in seqs], P, ids)
    if params["structure"] != "none":
        hypotheses["mfe"] = by_fraction([mfe(s) for s in seqs], P, ids)
    covariates = {"fraction": fk.categorical([np.arange(P)] * len(records), P, ids)}
    return FeatureSet(covariates=covariates, hypotheses=hypotheses, strata={})


# --- Catalog -----------------------------------------------------------------------------------

def _trend_plant(name: str, components: Sequence[str]):
    """Per component, a shift of the reads towards the heavier fractions: column (code, f) gets
    s_code * (f - (P - 1) / 2), s = 1 for a single code, else one standard normal value per code
    from derive(0, "plant", name, component), centred within each window position's 4 bases;
    scaled to a log-rate with population sd delta (featurekit.scale_effect)."""
    def plant(ds: Any, delta: float) -> dict[str, np.ndarray]:
        P = ds.units[0].length if ds.units else 1
        trend = np.arange(P) - (P - 1) / 2
        out = {}
        for c in components:
            f = ds.feature(c)
            n_codes = f.n_columns // P
            s = np.ones(1)
            if n_codes > 1:
                g = rng.derive(0, "plant", name, c).standard_normal(n_codes).reshape(-1, 4)
                s = (g - g.mean(axis=1, keepdims=True)).ravel()
            out[c] = fk.scale_effect(f, np.kron(s, trend), delta)
        return out
    return plant


CATALOG: tuple[tuple[str, tuple, str], ...] = (
    ("UAUG", ("uaug",), "an upstream ATG anywhere in the leader"),
    ("UORF", ("uorf",), "an upstream ORF: an ATG with an in-frame stop inside the leader"),
    ("UAUG_OOF", ("uaug_oof",), "an ATG without a stop in the leader, out of frame with the CDS"),
    ("UAUG_IF", ("uaug_if",), "an ATG without a stop in the leader, in frame with the CDS"),
    ("KOZAK", ("kozak",), "the bases at -5 .. -1 before the CDS start"),
    ("NT", ("nt",), "the bases of the last nt_window positions of the leader"),
    ("GC", ("gc",), "the GC content of the leader"),
    ("STRUCTURE", ("mfe",), "the minimum free energy of the folded leader"),
    ("SHUFFLED", ("shuffled",), "negative control: the UAUG labels permuted among the leaders"),
)


def catalog(params: Mapping[str, Any], available: Any) -> list[HypothesisDef]:
    """The catalog entries whose components are all `in` available (any container); no
    stratum (the null shuffles the fractions within each leader) and no extra baseline."""
    return [HypothesisDef(name=name, components=comps, plant=_trend_plant(name, comps),
                          description=text)
            for name, comps, text in CATALOG if all(c in available for c in comps)]


# --- The adapter -------------------------------------------------------------------------------

class MpraAdapter:
    name = "mpra_polysome"
    version = "1.0.0"
    param_defaults = PARAM_DEFAULTS
    analysis_defaults = ANALYSIS_DEFAULTS

    def read(self, manifest: Manifest, params: Mapping[str, Any]) -> MpraRaw:
        return read(manifest, params)

    def units(self, raw: MpraRaw, params: Mapping[str, Any]):
        return units(raw, params)

    def count_tables(self, manifest: Manifest):
        return count_tables(manifest)

    def features(self, raw: MpraRaw, records: Sequence[UnitRecord],
                 params: Mapping[str, Any]) -> FeatureSet:
        return features(raw, records, params)

    def catalog(self, params: Mapping[str, Any], available: Any) -> list[HypothesisDef]:
        return catalog(params, available)

    def mechanistic(self, raw: MpraRaw, records: Sequence[UnitRecord]) -> dict:
        return {}


ADAPTER = base.register(MpraAdapter())


# --- Conformance fixture -----------------------------------------------------------------------

FIXTURE_LEADERS = (        # 24 nt each; the CDS starts after the leader
    "GCCACCATGAAAGCTTAGCCACCA",     # uORF (ATG ... TAG in frame)
    "TTGACCGTATTCAAGGCTGGACCA",     # no ATG
    "CACGTTTATGCGGCAGCCAGTGCA",     # ATG out of frame with the CDS, no stop
    "ATCCGGTTAACGCTGATGCCGCAC",     # ATG in frame with the CDS, no stop
    "GCATTTGCGATTACCGGGTACGCA",
    "CCTGAAGTCGATGCTTAACGTGCA",
    "GGCTTACGCCAAGAGTCCAGTAGC",
    "TTTACGGACAGCCGAAGTCACGGT",
    "ACGTACGTACGTACGTACGTACGT",     # only in R1: MISSING_REPLICATE
    "CCCCGGGGAAAATTTTCCCCGGGG",     # 2 reads in R2: LOW_READS
)


def conformance_fixture(folder: str) -> str:
    """Write a small valid dataset into `folder` (two independent replicates whose fraction
    columns differ: R1 has 00 .. 03 and merges 02 and 03, R2 has 01 .. 03); return the manifest
    path."""
    os.makedirs(folder, exist_ok=True)
    gen = np.random.default_rng(20261113)

    def write(name: str, header: Sequence[str], rows: Sequence[Sequence[Any]]) -> None:
        lines = [",".join(header)] + [",".join(str(x) for x in r) for r in rows]
        with open(os.path.join(folder, name), "w", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(lines) + "\n")

    for rep, labels, leaders in (("r1", ("00", "01", "02", "03"), FIXTURE_LEADERS),
                                 ("r2", ("01", "02", "03"), FIXTURE_LEADERS[:-2]
                                  + FIXTURE_LEADERS[-1:])):
        rows = []
        for k, seq in enumerate(leaders):
            n = 2 if rep == "r2" and seq == FIXTURE_LEADERS[-1] else 30
            y = gen.multinomial(n, np.full(len(labels), 1 / len(labels)))
            rows.append([k, seq, *(f"{v}.0" for v in y), f"{n}.0"])
        write(f"{rep}.csv", ["", LEADER_COLUMN, *labels, "total"], rows)
    path = os.path.join(folder, "manifest.toml")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join([
            "[dataset]", 'id = "mpra_conformance"', 'adapter = "mpra_polysome"', "",
            "[params]", "fraction_map = [[0, 1, 2, 2], [0, 1, 2]]", "min_reads = 5",
            "n_groups = 4", "nt_window = 4", "",
            "[[replicates]]", 'id = "R1"', 'kind = "INDEPENDENT"', 'files = [{ path = "r1.csv" }]',
            "", "[[replicates]]", 'id = "R2"', 'kind = "INDEPENDENT"',
            'files = [{ path = "r2.csv" }]']) + "\n")
    return path
