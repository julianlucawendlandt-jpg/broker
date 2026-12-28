"""Layer 1: the JSON manifest each run writes, and the idempotence digest over it.

The manifest records what a reader needs in order to believe a number came from where it says
it did: the root seed, the git commit, the package versions, the pinned scorer version, every
parameter, the input file's checksum, and the wall-clock time of each phase.

One tension is worth stating rather than hiding. Idempotence here means that a re-run with the
same manifest produces byte-identical *row data*; the manifest itself cannot be byte-identical,
because it records wall-clock times, which differ between two correct runs. `digest` therefore
hashes everything except the `timings` section, and the idempotence check compares the TSVs
byte for byte and the manifests by digest. A deviation in either is a bug, not noise.

Checksums of a 15 GB input are not free, so `file_record` caches them in a sidecar next to the
file, keyed on size and modification time.
"""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import platform
import subprocess
import sys
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.types import content_hash

#: Packages whose versions are recorded. The scorer is recorded separately and prominently,
#: since every metric value in the analysis comes from it.
RECORDED_PACKAGES = ("cell-eval", "anndata", "scanpy", "polars", "numpy", "scipy", "h5py",
                     "pandas")

#: The section excluded from the idempotence digest, because two correct runs differ in it.
TIMING_SECTION = "timings"


@dataclass
class Manifest:
    """One run's manifest. Mutable while the run proceeds; written once at the end."""

    phase: str
    root_seed: int
    parameters: dict[str, Any] = field(default_factory=dict)
    inputs: dict[str, Any] = field(default_factory=dict)
    outputs: dict[str, Any] = field(default_factory=dict)
    environment: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)

    @classmethod
    def start(cls, phase: str, root_seed: int, parameters: Mapping[str, Any],
              repo: str | Path | None = None) -> Manifest:
        """A manifest for `phase`, with the environment already recorded."""
        return cls(phase=phase, root_seed=int(root_seed),
                   parameters={k: _plain(v) for k, v in sorted(parameters.items())},
                   environment=environment(repo))

    def add_input(self, name: str, path: str | Path, checksum: bool = True) -> None:
        """Record an input file: its path, size, modification time and (by default) checksum."""
        self.inputs[name] = file_record(path, checksum=checksum)

    def add_output(self, name: str, path: str | Path) -> None:
        """Record an output file: its path, size and checksum (outputs are small)."""
        self.outputs[name] = file_record(path, checksum=True, cache=False)

    def note(self, text: str) -> None:
        """Record something a reader of the results needs to know; notes reach the report."""
        self.notes.append(str(text))

    @contextmanager
    def timed(self, step: str) -> Iterator[None]:
        """Record the wall-clock seconds of `step`, whether or not it raises."""
        started = time.monotonic()
        try:
            yield
        finally:
            self.timings[step] = round(time.monotonic() - started, 3)

    def as_dict(self) -> dict[str, Any]:
        return {"phase": self.phase, "root_seed": self.root_seed,
                "parameters": self.parameters, "inputs": self.inputs,
                "outputs": self.outputs, "environment": self.environment,
                "notes": list(self.notes), TIMING_SECTION: dict(self.timings)}

    @property
    def digest(self) -> str:
        """The content hash of everything but the timings; two idempotent runs share it.

        Computed with the framework's `core.types.content_hash`, so a manifest digest and a
        framework result's provenance hash are the same kind of object.
        """
        body = {k: v for k, v in self.as_dict().items() if k != TIMING_SECTION}
        return content_hash(body)

    def write(self, path: str | Path) -> Path:
        """Write the manifest as indented JSON with sorted keys, plus its digest."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        body = {"digest": self.digest, **self.as_dict()}
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(body, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(path)
        return path


def environment(repo: str | Path | None = None) -> dict[str, Any]:
    """The interpreter, platform, git commit and recorded package versions."""
    return {"python": sys.version.split()[0], "platform": platform.platform(),
            "machine": platform.machine(), "cpu_count": os.cpu_count(),
            "git_commit": git_commit(repo), "packages": package_versions()}


def package_versions() -> dict[str, str]:
    """The installed version of each recorded package, "absent" where it is not installed."""
    out: dict[str, str] = {}
    for name in RECORDED_PACKAGES:
        try:
            out[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            out[name] = "absent"
    return out


def git_commit(repo: str | Path | None = None) -> str:
    """The commit of `repo` (this file's repository by default), with "-dirty" appended when
    the working tree has uncommitted changes; "unknown" where git cannot answer."""
    root = Path(repo) if repo is not None else Path(__file__).resolve().parent.parent
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True,
                              text=True, check=True, timeout=30).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain"], cwd=root, capture_output=True,
                               text=True, timeout=30).stdout.strip()
        return head + ("-dirty" if dirty else "")
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def file_record(path: str | Path, checksum: bool = True, cache: bool = True) -> dict[str, Any]:
    """{path, bytes, mtime, sha256} for one file; sha256 is None when `checksum` is False.

    With `cache`, the checksum of a large input is kept in a `<name>.sha256` sidecar keyed on
    size and modification time, so re-running a phase does not re-read 15 GB.
    """
    path = Path(path)
    stat = path.stat()
    record: dict[str, Any] = {"path": str(path), "bytes": stat.st_size,
                              "mtime": int(stat.st_mtime), "sha256": None}
    if checksum:
        record["sha256"] = (_cached_sha256(path, stat.st_size, int(stat.st_mtime))
                            if cache else sha256(path))
    return record


def sha256(path: str | Path, chunk: int = 1 << 23) -> str:
    """The SHA-256 of a file, read in 8 MiB chunks."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


def _cached_sha256(path: Path, size: int, mtime: int) -> str:
    """`sha256(path)`, cached in a sidecar keyed on (size, mtime)."""
    sidecar = path.with_name(path.name + ".sha256")
    key = {"bytes": size, "mtime": mtime}
    if sidecar.exists():
        try:
            cached = json.loads(sidecar.read_text(encoding="utf-8"))
            if {k: cached.get(k) for k in key} == key:
                return str(cached["sha256"])
        except (OSError, ValueError, KeyError):
            pass
    value = sha256(path)
    with suppress(OSError):
        sidecar.write_text(json.dumps({**key, "sha256": value}), encoding="utf-8")
    return value


def _plain(value: Any) -> Any:
    """A parameter as something JSON can hold, deterministically."""
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, list | tuple | set | frozenset):
        items = sorted(value, key=repr) if isinstance(value, set | frozenset) else value
        return [_plain(v) for v in items]
    if isinstance(value, int | float | str | bool) or value is None:
        return value
    return str(value)
