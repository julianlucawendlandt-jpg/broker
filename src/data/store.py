"""Layer 6: cache built datasets under a key that changes whenever anything that could change
the build changes (manifest fingerprint, adapter name and version, data-module version)."""
from __future__ import annotations

import json
import os
from typing import Any

from core.types import ReplicatedCounts, content_hash

from . import __version__ as DATA_VERSION
from . import assemble
from .adapters import base
from .contracts import ACCOUNT_FIELDS, BuildResult, Drop, Manifest, QCReport, ReadAccount

DATASET_FILE = "dataset.bin"
BUILD_FILE = "build.json"


def key(manifest: Manifest, adapter: Any) -> str:
    return content_hash((manifest.fingerprint, adapter.name, str(adapter.version), DATA_VERSION))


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
    tmp = path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)


def save(result: BuildResult, key: str, dir: str) -> str:
    """Write `<dir>/<key>/dataset.bin` and `build.json`; return the folder. The core's
    TypeError for a dataset holding mechanistic models propagates."""
    data = result.dataset.to_bytes()
    folder = os.path.join(dir, key)
    os.makedirs(folder, exist_ok=True)
    meta = {"qc": _qc_json(result.qc), "adapter": list(result.adapter)}
    _write_atomic(os.path.join(folder, BUILD_FILE),
                  json.dumps(meta, sort_keys=True, indent=1).encode("utf-8"))
    _write_atomic(os.path.join(folder, DATASET_FILE), data)
    return folder


def load(key: str, dir: str) -> BuildResult | None:
    """The cached BuildResult, or None if a file is missing or unreadable. The catalog is
    re-derived from the adapter (plants are code, not data)."""
    folder = os.path.join(dir, key)
    try:
        with open(os.path.join(folder, BUILD_FILE), "rb") as fh:
            meta = json.loads(fh.read().decode("utf-8"))
        with open(os.path.join(folder, DATASET_FILE), "rb") as fh:
            ds = ReplicatedCounts.from_bytes(fh.read())
        qc = _qc_from_json(meta["qc"])
        name, version = meta["adapter"]
        adapter = base.get(name)
        available = set(ds.covariates) | set(ds.hypotheses) | set(ds.strata)
        catalog = adapter.catalog(dict(ds.provenance["params"]), available)
    except Exception:                   # noqa: BLE001 - any damage means a cache miss
        return None
    return BuildResult(dataset=ds, qc=qc, catalog=tuple(catalog), adapter=(name, version))


def cached_build(manifest: Manifest, dir: str | None) -> tuple[BuildResult, bool]:
    """(BuildResult, hit). Without a dir, always builds. A dataset that cannot be serialised is
    built every time."""
    if dir is None:
        return assemble.build(manifest), False
    k = key(manifest, base.get(manifest.adapter))
    found = load(k, dir)
    if found is not None:
        return found, True
    result = assemble.build(manifest)
    try:
        save(result, k, dir)
    except TypeError:
        pass
    return result, False
