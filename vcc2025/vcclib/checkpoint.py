"""Layer 1: per-perturbation checkpoints, so an interrupted run resumes instead of restarting.

Phase 1 runs for hours. Each task writes its rows to a shard of its own,
`<store>/<perturbation>.tsv`, through a temporary file and an atomic move. Because the shards
are disjoint, the write path needs no lock at all; the only shared file is the `done.json`
index, which is updated under a lock.

Resuming is not "the file exists". A shard is only reusable when it was produced by the same
parameters, so each shard records a `parameter_digest` and a resume skips a perturbation only
when that digest matches the current run's. Changing the replicate count or the ladder
therefore invalidates the checkpoint, as it must.
"""
from __future__ import annotations

import json
import os
import time
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from core.types import content_hash

from .tables import read_table, write_table

#: How long to wait for the index lock before giving up (seconds). Generous: the lock is held
#: only for the microseconds of a JSON rewrite, so a wait this long means a stale lock.
LOCK_TIMEOUT = 300.0

#: A lock file older than this is treated as abandoned by a killed process and removed.
LOCK_STALE_AFTER = 120.0


class FileLock:
    """A lock on a path, taken by exclusive file creation (works on every platform here)."""

    def __init__(self, path: str | Path, timeout: float = LOCK_TIMEOUT) -> None:
        self.path = Path(str(path) + ".lock")
        self.timeout = float(timeout)

    def __enter__(self) -> FileLock:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                return self
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > LOCK_STALE_AFTER:
                        self.path.unlink(missing_ok=True)
                        continue
                except OSError:
                    pass
                if time.monotonic() > deadline:
                    raise TimeoutError(f"could not acquire {self.path}") from None
                time.sleep(0.05)

    def __exit__(self, *exc: object) -> None:
        self.path.unlink(missing_ok=True)


class Checkpoint:
    """The shard store of one phase.

        store = Checkpoint(out / "phase1" / "shards", columns=CEILING_RAW_COLUMNS,
                           parameters={"replicates": 50, "ladder": [25, 50, 100]})
        todo = [p for p in perturbations if not store.has(p)]
        ...
        store.put("TMSB4X", rows)            # in the worker
        rows = store.merged()                # in the parent, once every task is done
    """

    INDEX = "done.json"

    def __init__(self, directory: str | Path, columns: Sequence[str],
                 parameters: Mapping[str, Any]) -> None:
        self.directory = Path(directory)
        self.columns = tuple(columns)
        self.parameter_digest = content_hash({"columns": list(columns),
                                              "parameters": dict(parameters)})

    def shard_path(self, key: str) -> Path:
        """The shard of `key`. The name is sanitised, so a gene symbol with an odd character
        cannot escape the store directory."""
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in key)
        return self.directory / f"{safe}.tsv"

    def has(self, key: str) -> bool:
        """Whether `key` already has a shard from a run with these parameters."""
        return self.index().get(key) == self.parameter_digest

    def done(self) -> list[str]:
        """Every key with a reusable shard, sorted."""
        return sorted(k for k, d in self.index().items() if d == self.parameter_digest)

    def put(self, key: str, rows: Iterable[Mapping[str, Any]]) -> Path:
        """Write `key`'s rows and record it in the index. Called in the worker process."""
        path = write_table(self.shard_path(key), self.columns, rows)
        with FileLock(self.directory / self.INDEX):
            index = self.index()
            index[key] = self.parameter_digest
            self._write_index(index)
        return path

    def get(self, key: str) -> list[dict[str, str]]:
        """One shard's rows as text."""
        return read_table(self.shard_path(key))

    def merged(self) -> list[dict[str, str]]:
        """Every reusable shard's rows, in key order."""
        return [row for key in self.done() for row in self.get(key)]

    def index(self) -> dict[str, str]:
        """{key: parameter digest} of the shards written so far."""
        path = self.directory / self.INDEX
        if not path.exists():
            return {}
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {str(k): str(v) for k, v in loaded.items()} if isinstance(loaded, dict) else {}

    def _write_index(self, index: Mapping[str, str]) -> None:
        path = self.directory / self.INDEX
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(dict(sorted(index.items())), indent=1), encoding="utf-8")
        tmp.replace(path)
