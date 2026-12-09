"""Content-addressed cache of training results (SPEC 7.4).

An entry is keyed by (stage, task, family, replicate, split digest, data digest, config digest,
seed index, role). The data digest is beyond the spec's key list: it makes a change of the data
(for example a new kappa) a miss rather than a stale hit. The full key is stored inside the file;
a file whose stored key differs from the requested one is a miss, never a stale hit.

Writes go to a temporary file in the same directory followed by os.replace, so an interrupted
run leaves either the old entry or the new one, and a rerun resumes where it stopped.

Roles: DECISION and AA hold per-example shard losses of one seed. ORACLE holds the mean audit
loss u of one seed and, for oracle seed 100 + s, the per-example losses on validation shard s
(the extra A/A pairs of SPEC 7.8). ORACLE_SUM (seed index "SUM") holds the running seed-sum of per-example audit
losses of one configuration, float32, written after all its oracle seeds.
"""
from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .types import canonical_json, sha256_text

# Part of every key. Raised when the content of an entry changes, so entries written in an older
# layout are misses and get retrained rather than read. 2: ORACLE entries hold shard losses.
FORMAT = 2


@dataclass(frozen=True)
class Key:
    stage: str
    task: str
    family: str
    replicate: int
    split: str
    data: str
    config: str
    seed: int | str
    role: str
    format: int = FORMAT

    def as_dict(self) -> dict[str, Any]:
        return {"format": self.format, "stage": self.stage, "task": self.task,
                "family": self.family, "replicate": self.replicate, "split": self.split, "data": self.data,
                "config": self.config, "seed": self.seed, "role": self.role}

    def text(self) -> str:
        return canonical_json(self.as_dict())

    def relpath(self) -> Path:
        name = f"{self.config[:16]}_{self.seed}_{sha256_text(self.text())[:12]}.npz"
        return Path(self.stage, self.task, self.family, f"r{self.replicate:03d}", self.role,
                    name)


class MissingEntries(RuntimeError):
    def __init__(self, keys: list[Key]):
        self.keys = keys
        shown = "\n  ".join(k.text() for k in keys[:50])
        more = f"\n  ... and {len(keys) - 50} more" if len(keys) > 50 else ""
        super().__init__(f"{len(keys)} cache entries are missing; run train first:\n  "
                         f"{shown}{more}")


class Cache:
    def __init__(self, root: str | Path):
        self.root = Path(root)

    def path(self, key: Key) -> Path:
        return self.root / key.relpath()

    def get(self, key: Key) -> dict[str, Any] | None:
        """The entry's arrays and its meta mapping (under "meta"), or None on a miss."""
        p = self.path(key)
        if not p.exists():
            return None
        try:
            with np.load(p, allow_pickle=False) as z:
                stored = str(z["key"][()])
                if stored != key.text():
                    return None
                out: dict[str, Any] = {k: np.array(z[k]) for k in z.files
                                       if k not in ("key", "meta")}
                out["meta"] = json.loads(str(z["meta"][()]))
                return out
        except (OSError, ValueError, KeyError, EOFError):
            return None          # a damaged file is a miss; the rerun overwrites it

    def has(self, key: Key) -> bool:
        return self.get(key) is not None

    def put(self, key: Key, meta: Mapping[str, Any], **arrays: np.ndarray) -> None:
        p = self.path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".tmp_", suffix=".npz")
        try:
            with os.fdopen(fd, "wb") as f:
                np.savez(f, key=np.array(key.text()), meta=np.array(canonical_json(meta)),
                         **arrays)
            os.replace(tmp, p)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
