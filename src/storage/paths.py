"""The DATA_ROOT layout, and the rules for the relative paths of a snapshot's files.

    DATA_ROOT/
      .layout                                    {"layout": 1}; written once, checked at start
      .lock                                      held by the one process using this root
      blobs/<tenant>/<d[0:2]>/<d[2:4]>/<digest>  committed file bytes, read-only
      staging/<snapshot_id>/files/<relpath>      files of a PENDING snapshot
      work/<work_id>/<relpath>                   a snapshot copied for one build
      builds/<snapshot_id>/<key>/                data.store cache of that snapshot's builds
      adapters/                                  adapter home: published adapters and .drafts/
      learned/                                   learned sets (data.learned)
      discovery/                                 discovery runs (data.discovery_runs)
      featurespecs/                              stored feature specs and their .drafts/
      tmp/                                       temporary files for atomic writes

Everything lies on one filesystem, so every move is an atomic `os.replace`. This module is the
only one that builds these paths; a blob path is made only from a checked (tenant, digest).
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import stat
from collections.abc import Callable, Sequence

from .errors import LayoutError, RelpathError

LAYOUT = 1
LAYOUT_FILE = ".layout"
LOCK_FILE = ".lock"
DIRECTORIES = ("blobs", "staging", "work", "builds", "adapters", "learned", "discovery",
               "featurespecs", "tmp")
SAME_DEVICE = ("tmp", "staging", "blobs", "work", "builds")
MANIFEST = "manifest.toml"

TENANT = re.compile(r"[a-z0-9_-]{1,64}\Z")
DIGEST = re.compile(r"[0-9a-f]{32}\Z")
ID = re.compile(r"[a-z]+_[0-9a-f]{16}\Z")        # snap_..., pull_...: storage.db.new_id
WORK_ID = re.compile(r"[0-9a-f]{32}\Z")

MAX_SEGMENT_BYTES = 255
MAX_PATH_BYTES = 1024
MAX_DEPTH = 32
# Not allowed in a file name on Windows (the development platform), beyond "/", "\" and ":".
WINDOWS_FORBIDDEN = frozenset('<>"|?*')
WINDOWS_DEVICES = frozenset({"con", "prn", "aux", "nul",
                             *(f"com{i}" for i in range(1, 10)),
                             *(f"lpt{i}" for i in range(1, 10))})


def check_tenant(tenant: str) -> str:
    if not isinstance(tenant, str) or not TENANT.match(tenant):
        raise ValueError(f"invalid tenant {tenant!r}")
    return tenant


def check_digest(digest: str) -> str:
    if not isinstance(digest, str) or not DIGEST.match(digest):
        raise ValueError(f"invalid digest {digest!r}")
    return digest


def _check_id(value: str, pattern: re.Pattern[str] = ID) -> str:
    if not isinstance(value, str) or not pattern.match(value):
        raise ValueError(f"invalid id {value!r}")
    return value


class DataRoot:
    """The paths under one data root. Building a path touches no file."""

    def __init__(self, path: str):
        self.path = os.path.abspath(path)

    def _sub(self, *parts: str) -> str:
        return os.path.join(self.path, *parts)

    @property
    def blobs(self) -> str:
        return self._sub("blobs")

    @property
    def staging(self) -> str:
        return self._sub("staging")

    @property
    def work(self) -> str:
        return self._sub("work")

    @property
    def builds(self) -> str:
        return self._sub("builds")

    @property
    def adapters(self) -> str:
        return self._sub("adapters")

    @property
    def tmp(self) -> str:
        return self._sub("tmp")

    @property
    def lock_file(self) -> str:
        return self._sub(LOCK_FILE)

    def blob(self, tenant: str, digest: str) -> str:
        check_tenant(tenant)
        check_digest(digest)
        return self._sub("blobs", tenant, digest[0:2], digest[2:4], digest)

    def staging_dir(self, snapshot_id: str) -> str:
        return self._sub("staging", _check_id(snapshot_id))

    def staging_files(self, snapshot_id: str) -> str:
        return os.path.join(self.staging_dir(snapshot_id), "files")

    def staged(self, snapshot_id: str, relpath: str) -> str:
        """The staged file of a checked relpath."""
        return os.path.join(self.staging_files(snapshot_id), *relpath.split("/"))

    def builds_for(self, snapshot_id: str) -> str:
        return self._sub("builds", _check_id(snapshot_id))

    def work_dir(self, work_id: str) -> str:
        return self._sub("work", _check_id(work_id, WORK_ID))


def check(root: str) -> DataRoot:
    """Prepare a data root: refuse a missing layout marker in a non-empty root or another
    layout; create the directories (mode 0700 on POSIX); refuse if tmp, staging, blobs, work and
    builds lie on different devices. LayoutError names the problem."""
    data_root = DataRoot(root)
    path = data_root.path
    if os.path.exists(path) and not os.path.isdir(path):
        raise LayoutError(f"the data root {path} is not a directory")
    os.makedirs(path, mode=0o700, exist_ok=True)
    marker = os.path.join(path, LAYOUT_FILE)
    if os.path.exists(marker):
        try:
            with open(marker, encoding="utf-8") as fh:
                found = json.load(fh)
        except (OSError, ValueError) as err:
            raise LayoutError(f"cannot read {marker}: {err}") from None
        if not isinstance(found, dict) or found.get("layout") != LAYOUT:
            raise LayoutError(f"{marker} declares {found!r}; this service uses layout {LAYOUT}")
    elif os.listdir(path):
        raise LayoutError(f"the data root {path} is not empty but has no {LAYOUT_FILE}; it was "
                          "not created by this service")
    else:
        write_text_atomic(marker, json.dumps({"layout": LAYOUT}) + "\n", tmp_dir=path)
    if os.name == "posix":
        os.chmod(path, 0o700)
    for name in DIRECTORIES:
        os.makedirs(os.path.join(path, name), mode=0o700, exist_ok=True)
    devices = {name: os.stat(os.path.join(path, name)).st_dev for name in SAME_DEVICE}
    if len(set(devices.values())) > 1:
        raise LayoutError(f"{', '.join(SAME_DEVICE)} under {path} must be on one filesystem "
                          f"(devices: {devices})")
    return data_root


def write_text_atomic(path: str, text: str, tmp_dir: str) -> None:
    """Write `text` to a temporary file in tmp_dir, then move it to path."""
    tmp = os.path.join(tmp_dir, f".{os.path.basename(path)}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def make_writable(path: str) -> None:
    """Clear the read-only attribute (Windows) or mode, so the file can be removed."""
    with contextlib.suppress(FileNotFoundError):
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)


def remove_file(path: str) -> None:
    """Remove a file, read-only or not; no error if it is absent."""
    make_writable(path)
    with contextlib.suppress(FileNotFoundError):
        os.remove(path)


def remove_tree(path: str) -> None:
    """Remove a directory tree, read-only files included; no error if it is absent."""
    def retry(function: Callable[[str], object], target: str, _exc: BaseException) -> None:
        make_writable(target)
        function(target)

    if os.path.lexists(path):
        shutil.rmtree(path, onexc=retry)


def empty_dir(path: str) -> None:
    """Remove everything inside a directory (the directory stays)."""
    for name in os.listdir(path):
        child = os.path.join(path, name)
        if os.path.isdir(child) and not os.path.islink(child):
            remove_tree(child)
        else:
            remove_file(child)


# --- Relative paths inside a snapshot --------------------------------------------------------

def _problems(name: str, path: str) -> list[str]:
    """Every problem of one name ("/"-separated `path`); an absolute or drive-qualified name
    has only that one."""
    if path.startswith("/") or ":" in path:
        return [f"{name!r} is not a relative path"]
    problems = []
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in path):
        problems.append(f"{name!r} has a control character")
    if any(c in WINDOWS_FORBIDDEN for c in path):
        problems.append(f"{name!r} has one of the characters {''.join(sorted(WINDOWS_FORBIDDEN))}")
    segments = path.split("/")
    if any(s in ("", ".", "..") for s in segments):
        problems.append(f"{name!r} has an empty, '.' or '..' segment")
    if any(s not in (".", "..") and s.endswith((" ", ".")) for s in segments):
        problems.append(f"{name!r} has a segment ending in a space or '.'")
    if any(s.split(".")[0].rstrip(" ").casefold() in WINDOWS_DEVICES for s in segments):
        problems.append(f"{name!r} has a segment named like a Windows device (CON, NUL, ...)")
    if any(len(s.encode("utf-8")) > MAX_SEGMENT_BYTES for s in segments):
        problems.append(f"{name!r} has a segment over {MAX_SEGMENT_BYTES} bytes")
    if len(path.encode("utf-8")) > MAX_PATH_BYTES:
        problems.append(f"{name!r} is over {MAX_PATH_BYTES} bytes")
    if len(segments) > MAX_DEPTH:
        problems.append(f"{name!r} is deeper than {MAX_DEPTH} segments")
    return problems


def check_relpaths(names: Sequence[str | None]) -> list[str]:
    """The relative paths of these file names, "\\" read as "/". RelpathError listing every
    problem: a missing name; a leading "/"; a ":"; a control character (U+0000 to U+001F,
    U+007F); one of <>"|?*; an empty, "." or ".." segment; a segment ending in a space or ".";
    a segment named like a Windows device; a segment over 255 bytes UTF-8; a path over 1024
    bytes or deeper than 32 segments; two names equal under `str.casefold()`."""
    problems: list[str] = []
    paths: list[str] = []
    for name in names:
        if not name:
            problems.append("a file has no name")
            continue
        path = name.replace("\\", "/")
        found = _problems(name, path)
        problems += found
        if not found:
            paths.append(path)
    same: dict[str, list[str]] = {}
    for path in paths:
        same.setdefault(path.casefold(), []).append(path)
    problems += [f"{group[0]!r} is given more than once (names that differ only in case are "
                 "the same)" for group in same.values() if len(group) > 1]
    if problems:
        raise RelpathError(problems)
    return paths
