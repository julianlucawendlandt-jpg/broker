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

The adapter only loads (separation spec 4): its features and catalog are the feature spec
`mpra_polysome.default` (`data.features.presets.mpra`).
"""
from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from .. import featurekit as fk
from ..contracts import Drop, LongCounts, Manifest, ManifestError, ReaderError, UnitRecord
from ..featurekit import hash64 as leader_hash
from . import base
from .utils import tables

LEADER_COLUMN = "utr"
STRUCTURE_MODES = ("none", "vienna")

PARAM_DEFAULTS: dict[str, Any] = {
    "fraction_map": (),
    "min_reads": 20,
    "max_units": 0,
    "n_groups": 20,
    "structure": "none",
}
# The adapter's analysis defaults (separation spec 7.2); the feature-owned ones are the preset's.
ANALYSIS_DEFAULTS: dict[str, Any] = {
    "n_folds": 5,
    "bin_widths": (1, 3),
    "min_total": 20,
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

def leader_id(seq: str) -> str:
    """The unit id of a leader: leader_hash("id", seq) as 16 hex digits."""
    return format(leader_hash("id", seq), "016x")


def read_table(path: str) -> tuple[tuple[str, ...], list[str], np.ndarray]:
    """(fraction labels in file order, leaders, counts: one int64 row per leader and one column
    per fraction). Leaders are upper case with U as T. ReaderError (file and line) for a missing
    `utr` column, no fraction column, a wrong number of fields, an empty or repeated leader and
    a count that is not a non-negative integer."""
    return tables.read_wide(path, unit_column=LEADER_COLUMN, normalize="upper_t",
                            unit_noun="leader", position_noun="fraction")


def check_params(manifest: Manifest, params: Mapping[str, Any]) -> list[str]:
    """Every problem of the resolved parameters (empty if none)."""
    problems = []
    if params["structure"] not in STRUCTURE_MODES:
        problems.append(f"param structure {params['structure']!r} not in {STRUCTURE_MODES}")
    for name, low in (("min_reads", 0), ("max_units", 0), ("n_groups", 1)):
        if params[name] < low:
            problems.append(f"param {name} = {params[name]} is below {low}")
    return problems + tables.check_position_map(params["fraction_map"],
                                                len(manifest.replicates), "fraction_map")


def count_tables_of(manifest: Manifest, params: Mapping[str, Any]) -> list[CountTable]:
    """Every declared file read and aligned to positions (manifest order). ReaderError if two
    different leaders share an id; ManifestError if the files map onto different numbers of
    positions."""
    out: list[CountTable] = []
    owner: dict[str, str] = {}
    for k, rep in enumerate(manifest.replicates):
        for f in rep.files:
            labels, leaders, values = read_table(f.path)
            positions = tables.file_positions(params["fraction_map"], k, len(labels), f.path,
                                              "fraction_map", "fraction")
            ids = tuple(leader_id(s) for s in leaders)
            for uid, seq in zip(ids, leaders, strict=True):
                if owner.setdefault(uid, seq) != seq:
                    raise ReaderError(f.path, None, f"leaders {owner[uid]!r} and {seq!r} share "
                                      f"the id {uid}")
            out.append(CountTable(replicate=rep.id, channel=f.channel, relpath=f.relpath,
                                  unit_ids=ids, leaders=tuple(leaders),
                                  counts=tables.align(values, positions)))
    tables.check_widths({t.relpath: t.counts.shape[1] for t in out}, "fraction_map")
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
    return fk.hash_bucket("group", seq, n_groups)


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
