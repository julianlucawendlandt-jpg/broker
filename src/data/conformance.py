"""Layer 3: the checks every adapter must pass (test support, not used at run time).

Each adapter module provides `conformance_fixture(folder) -> manifest path`, which writes a
small valid dataset. Every check takes that fixture and an empty working folder and returns the
list of failures (empty if the check passes).

CF-02 shuffles count files line by line, so adapters must use line-based count files with one
header line (docs/DATA_SPEC_CHANGES.md, DS-08).
"""
from __future__ import annotations

import dataclasses
import os
import shutil
from collections.abc import Callable
from typing import Any

import numpy as np

from core.types import AnalysisSpec, InvalidSpec, content_hash, values_equal

from . import assemble, manifest
from .adapters import base
from .adapters.load.adapter import SpecAdapter
from .adapters.utils.spec import Learned
from .contracts import BuildResult, Manifest

Fixture = Callable[[str], str]


def _build(path: str) -> BuildResult:
    return assemble.build(manifest.load(path))


def _count_files(m: Manifest) -> list[str]:
    return sorted({f.path for r in m.replicates for f in r.files})


def cf01_build_and_accounts(fixture: Fixture, work: str) -> list[str]:
    """Build succeeds; every ReadAccount is conserved; each (replicate, channel)'s assigned
    count equals the sum of its arrays."""
    try:
        b = _build(fixture(os.path.join(work, "cf01")))
    except Exception as err:            # noqa: BLE001 - report, do not raise
        return [f"build failed: {type(err).__name__}: {err}"]
    out = [f"{key}: account not conserved" for key, a in b.qc.reads.items() if not a.is_conserved]
    for key, a in b.qc.reads.items():
        held = sum(int(x.sum()) for x in b.dataset.counts[key])
        if held != a.assigned:
            out.append(f"{key}: assigned {a.assigned}, arrays hold {held}")
    return out


def data_hash(ds: Any) -> str:
    """content_hash of every dataset field except provenance (which holds the file digests)."""
    return content_hash({f.name: getattr(ds, f.name) for f in dataclasses.fields(ds)
                         if f.name != "provenance"})


def cf02_order_and_global_seed(fixture: Fixture, work: str) -> list[str]:
    """Building under another NumPy global seed gives the same dataset content hash; shuffling
    the rows of every count file gives the same data (every field but provenance, whose file
    digests change with the bytes; docs/DATA_SPEC_CHANGES.md, DS-08)."""
    path = fixture(os.path.join(work, "cf02"))
    np.random.seed(0)
    first = _build(path).dataset
    np.random.seed(12345)
    out = [] if _build(path).dataset.content_hash == first.content_hash else [
        "content hash depends on the NumPy global seed"]
    gen = np.random.default_rng(1)
    for f in _count_files(manifest.load(path)):
        with open(f, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        body = [lines[k] for k in gen.permutation(len(lines) - 1) + 1]
        with open(f, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join([lines[0], *body]) + "\n")
    if data_hash(_build(path).dataset) != data_hash(first):
        out.append("data changed after shuffling the rows of the count files")
    return out


def cf03_location(fixture: Fixture, work: str) -> list[str]:
    """Copying the folder elsewhere gives the same dataset content hash."""
    folder = os.path.join(work, "cf03", "a")
    path = fixture(folder)
    copy = os.path.join(work, "cf03", "elsewhere", "b")
    shutil.copytree(folder, copy)
    a = _build(path).dataset.content_hash
    b = _build(os.path.join(copy, os.path.basename(path))).dataset.content_hash
    return [] if a == b else ["content hash depends on the folder's location"]


def cf04_counts_only_change_counts(fixture: Fixture, work: str) -> list[str]:
    """Doubling every count (every count file declared twice) doubles the counts and leaves
    covariates, hypotheses and strata identical."""
    m = manifest.load(fixture(os.path.join(work, "cf04")))
    doubled = dataclasses.replace(m, replicates=tuple(
        dataclasses.replace(r, files=r.files + r.files) for r in m.replicates))
    a, b = assemble.build(m).dataset, assemble.build(doubled).dataset
    out = []
    for name in ("units", "covariates", "hypotheses", "strata"):
        if not values_equal(getattr(a, name), getattr(b, name)):
            out.append(f"{name} changed when the counts doubled")
    if set(a.counts) != set(b.counts) or any(
            not values_equal(tuple(2 * x for x in a.counts[k]), b.counts[k]) for k in a.counts):
        out.append("counts did not double")
    return out


def cf05_units(fixture: Fixture, work: str) -> list[str]:
    """Unit ids are sorted, groups are non-empty strings and 0 <= anchor < length."""
    ds = _build(fixture(os.path.join(work, "cf05"))).dataset
    ids = [u.id for u in ds.units]
    out = [] if ids == sorted(ids) else ["unit ids are not sorted"]
    out += [f"unit {u.id}: group {u.group!r}" for u in ds.units
            if not (isinstance(u.group, str) and u.group)]
    out += [f"unit {u.id}: anchor {u.anchor}, length {u.length}" for u in ds.units
            if not 0 <= u.anchor < u.length]
    return out


def cf06_contract(fixture: Fixture, work: str) -> list[str]:
    """check_contract finds nothing, and every catalog entry becomes a valid AnalysisSpec
    (bundle, plant names and plant lengths)."""
    path = fixture(os.path.join(work, "cf06"))
    m = manifest.load(path)
    b = _build(path)
    ds = b.dataset
    out = list(assemble.check_contract(ds, b.catalog, base.for_manifest(m).analysis_defaults))
    for h in b.catalog:
        plants = {} if h.plant is None else {h.name: h.plant(ds, 0.5)}
        try:
            AnalysisSpec(hypotheses=(h.name,), bundles={h.name: h.components}, plants=plants)
        except InvalidSpec as err:
            out.append(f"catalog {h.name!r}: {err}")
        for c, v in plants.get(h.name, {}).items():
            if np.size(v) != ds.feature(c).n_columns:
                out.append(f"catalog {h.name!r}: plant for {c!r} has {np.size(v)} values")
    return out


def cf07_fingerprint(fixture: Fixture, work: str) -> list[str]:
    """Changing one byte of one count file changes provenance.manifest_fingerprint."""
    path = fixture(os.path.join(work, "cf07"))
    before = _build(path).dataset.provenance["manifest_fingerprint"]
    target = _count_files(manifest.load(path))[0]
    with open(target, "rb") as fh:
        data = bytearray(fh.read())
    data[-1] ^= 1
    with open(target, "wb") as fh:
        fh.write(bytes(data))
    after = manifest.load(path).fingerprint
    return [] if before != after else ["fingerprint unchanged after a one-byte change"]


def cf08_learned_features(fixture: Fixture, work: str) -> list[str]:
    """Discovery spec CF-08: two builds give every learned feature the same values, and every
    unit without a value has a reason (USED_FOR_DISCOVERY or SEQ_TOO_SHORT)."""
    path = fixture(os.path.join(work, "cf08"))
    adapter = base.for_manifest(manifest.load(path))
    names = ([f.name for f in adapter.spec.features if isinstance(f.source, Learned)]
             if isinstance(adapter, SpecAdapter) else [])
    if not names:
        return []
    a, b = _build(path).dataset, _build(path).dataset
    out = [f"learned feature {n} changed between two builds" for n in names
           if n in a.hypotheses and not values_equal(a.hypotheses[n], b.hypotheses[n])]
    missing = {n: a.hypotheses[n].missing for n in names if n in a.hypotheses}
    dropped = adapter.learned_dropped([u.id for u in a.units], missing)
    out += [f"learned feature {n}: {int(missing[n].sum())} units without a value, "
            f"{sum(dropped[n].values())} with a reason" for n in missing
            if sum(dropped[n].values()) != int(missing[n].sum())]
    return out


CHECKS = {"CF-01": cf01_build_and_accounts, "CF-02": cf02_order_and_global_seed,
          "CF-03": cf03_location, "CF-04": cf04_counts_only_change_counts,
          "CF-05": cf05_units, "CF-06": cf06_contract, "CF-07": cf07_fingerprint,
          "CF-08": cf08_learned_features}


def run_all(fixture: Fixture, work: str) -> dict[str, list[str]]:
    """{check id: failures} for every check."""
    return {cid: check(fixture, work) for cid, check in CHECKS.items()}
