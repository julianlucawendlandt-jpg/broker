"""Layer 6: cache built datasets under a key that changes whenever anything that could change
the build changes (manifest fingerprint, adapter name and version, a stored adapter's
definition_hash, data-module version, and the feature selection: the feature spec's name,
version and definition hash, its resolved params and the learned set ids)."""
from __future__ import annotations

import contextlib
import json
import os
import tempfile
from typing import Any

from core.types import ReplicatedCounts, content_hash

from . import __version__ as DATA_VERSION
from . import assemble, materialize
from .adapters import base
from .contracts import (
    ACCOUNT_FIELDS,
    BuildResult,
    Drop,
    FeatureSelection,
    Manifest,
    QCReport,
    ReadAccount,
)

DATASET_FILE = "dataset.bin"
BUILD_FILE = "build.json"


def key(manifest: Manifest, adapter: Any, selection: FeatureSelection | None = None) -> str:
    parts = (manifest.fingerprint, adapter.name, str(adapter.version), DATA_VERSION)
    if getattr(adapter, "kind", None) == "stored":
        parts += (adapter.definition_hash,)
    parts += materialize.selection_key(manifest, adapter, selection)
    return content_hash(parts)


def _qc_json(q: QCReport) -> dict:
    return {"units_annotated": q.units_annotated, "units_kept": q.units_kept,
            "drops": [[d.unit_id, d.reason] for d in q.drops],
            "reads": [[rep, ch, *(getattr(a, f) for f in ACCOUNT_FIELDS)]
                      for (rep, ch), a in q.reads.items()],
            "depth": {rep: list(v) for rep, v in q.depth.items()}}


def _qc_from_json(d: dict) -> QCReport:
    return QCReport(units_annotated=int(d["units_annotated"]), units_kept=int(d["units_kept"]),
                    drops=tuple(Drop(u, r) for u, r in d["drops"]),
                    reads={(r[0], r[1]): ReadAccount(*(int(x) for x in r[2:])) for r in d["reads"]},
                    depth={rep: tuple(v) for rep, v in d["depth"].items()})


def _write_atomic(path: str, data: bytes) -> None:
    """Write through a temporary file of its own in the same folder, then rename: concurrent
    writers of one key never share a temporary file, and readers see a whole file or none."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def save(result: BuildResult, key: str, dir: str) -> str:
    """Write `<dir>/<key>/dataset.bin` and `build.json`; return the folder. The core's
    TypeError for a dataset holding mechanistic models propagates."""
    data = result.dataset.to_bytes()
    folder = os.path.join(dir, key)
    os.makedirs(folder, exist_ok=True)
    meta = {"qc": _qc_json(result.qc), "adapter": list(result.adapter),
            "features": list(result.features),
            "exclusions": {k: dict(v) for k, v in result.exclusions.items()}}
    _write_atomic(os.path.join(folder, BUILD_FILE),
                  json.dumps(meta, sort_keys=True, indent=1).encode("utf-8"))
    _write_atomic(os.path.join(folder, DATASET_FILE), data)
    return folder


def with_catalog(ds: ReplicatedCounts, report: QCReport, name: str, version: str,
                 features: tuple = (), exclusions: Any = None) -> BuildResult:
    """The BuildResult of a dataset built elsewhere (the cache, a worker process): its catalog,
    feature spec and roles re-derived from its provenance (plants are code, not data). The
    exclusions, when not given, are re-counted from the drops (`materialize.exclusions_of`)."""
    catalog, spec, roles = materialize.rebuild_catalog(ds)
    return BuildResult(dataset=ds, qc=report, catalog=tuple(catalog), adapter=(name, version),
                       features=tuple(features) or spec, roles=roles,
                       exclusions=(materialize.exclusions_of(ds, report) if exclusions is None
                                   else exclusions))


def load(key: str, dir: str) -> BuildResult | None:
    """The cached BuildResult, or None if a file is missing or unreadable. The catalog is
    re-derived from the feature spec (plants are code, not data)."""
    folder = os.path.join(dir, key)
    try:
        with open(os.path.join(folder, BUILD_FILE), "rb") as fh:
            meta = json.loads(fh.read().decode("utf-8"))
        with open(os.path.join(folder, DATASET_FILE), "rb") as fh:
            ds = ReplicatedCounts.from_bytes(fh.read())
        name, version = meta["adapter"]
        return with_catalog(ds, _qc_from_json(meta["qc"]), name, version,
                            tuple(meta.get("features", ())), meta.get("exclusions"))
    except Exception:                   # noqa: BLE001 - any damage means a cache miss
        return None


def cached_build(manifest: Manifest, dir: str | None,
                 selection: FeatureSelection | None = None) -> tuple[BuildResult, bool]:
    """(BuildResult, hit). Without a dir, always builds. A dataset that cannot be serialised is
    built every time."""
    if dir is None:
        return assemble.build(manifest, selection), False
    k = key(manifest, base.for_manifest(manifest), selection)
    found = load(k, dir)
    if found is not None:
        return found, True
    result = assemble.build(manifest, selection)
    try:
        save(result, k, dir)
    except TypeError:
        pass
    return result, False
