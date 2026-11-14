"""A stored adapter's directory (section 3.1): the layout rules, reading it, and its hash.

    adapter.yaml          the contract
    logic/*.star          Starlark modules named in adapter.yaml (optional)
    fixture/manifest.toml a small dataset for conformance, with its files
    DEFINITION_HASH       written on publish

Every path segment matches NAME_SEGMENT; no symlinks, no "..", no absolute paths; at most
`max_mb` MB in all, of which adapter.yaml and logic/ at most spec.MAX_SPEC_BYTES.
"""
from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass

from core.types import FrozenMap

from .errors import SpecError
from .spec import LOGIC_FILE, MAX_SPEC_BYTES

SPEC_FILE = "adapter.yaml"
LOGIC_DIR = "logic"
FIXTURE_DIR = "fixture"
HASH_FILE = "DEFINITION_HASH"
FIXTURE_MANIFEST = "manifest.toml"
TOP_LEVEL = (SPEC_FILE, LOGIC_DIR, FIXTURE_DIR, HASH_FILE)
NAME_SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\Z")
MAX_DEFINITION_MB = 50.0


@dataclass(frozen=True)
class StoredDefinition:
    """The files of a definition directory that builds read, and its hashes."""
    root: str                       # absolute path of the directory
    spec_text: str                  # adapter.yaml
    logic: Mapping                  # file name under logic/ -> text
    definition_hash: str            # of adapter.yaml and logic/ as they are now
    recorded_hash: str | None       # DEFINITION_HASH, if written

    @property
    def fixture(self) -> str:
        return os.path.join(self.root, FIXTURE_DIR)

    @property
    def fixture_manifest(self) -> str:
        return os.path.join(self.root, FIXTURE_DIR, FIXTURE_MANIFEST)


def path_problems(relpath: str) -> list[str]:
    """Why a relative path ("/"-separated) breaks the naming rules (empty if it does not)."""
    if relpath.startswith("/") or "\\" in relpath or ":" in relpath:
        return [f"{relpath!r} is not a relative path with '/' separators"]
    bad = [p for p in relpath.split("/") if p in ("", ".", "..") or not NAME_SEGMENT.match(p)]
    return [f"{relpath!r}: segment {p!r} is not allowed" for p in bad]


def walk(root: str) -> Iterator[tuple[str, str, bool]]:
    """(relative path, absolute path, is a link) of every file and directory under root."""
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        for name in sorted(dirnames) + sorted(filenames):
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            yield rel, path, os.path.islink(path) or os.path.isjunction(path)


def layout_problems(root: str, max_mb: float = MAX_DEFINITION_MB) -> list[str]:
    """Every way the directory breaks the layout rules (empty if none)."""
    problems: list[str] = []
    total = spec_bytes = 0
    for rel, path, link in walk(root):
        problems += path_problems(rel)
        if link:
            problems.append(f"{rel!r} is a symbolic link")
            continue
        top = rel.split("/")[0]
        if top not in TOP_LEVEL:
            problems.append(f"{rel!r} is not part of a definition (allowed: "
                            f"{', '.join(TOP_LEVEL)})")
        if os.path.isdir(path):
            if top != FIXTURE_DIR and rel not in (LOGIC_DIR, FIXTURE_DIR):
                problems.append(f"{rel!r}: only fixture/ may hold directories")
            continue
        size = os.path.getsize(path)
        total += size
        if rel == SPEC_FILE or top == LOGIC_DIR:
            spec_bytes += size
        if top == LOGIC_DIR and not LOGIC_FILE.match(rel.removeprefix(LOGIC_DIR + "/")):
            problems.append(f"{rel!r}: logic/ holds only .star files")
    for required in (SPEC_FILE, f"{FIXTURE_DIR}/{FIXTURE_MANIFEST}"):
        if not os.path.isfile(os.path.join(root, *required.split("/"))):
            problems.append(f"missing {required}")
    if spec_bytes > MAX_SPEC_BYTES:
        problems.append(f"adapter.yaml and logic/ hold {spec_bytes} bytes; the limit is "
                        f"{MAX_SPEC_BYTES}")
    if total > max_mb * 2 ** 20:
        problems.append(f"the definition holds {total} bytes; the limit is {max_mb:g} MB")
    return problems


def hash_files(files: Sequence[tuple[str, bytes]]) -> str:
    """SHA-256 over the (relative path, bytes) pairs sorted by path, each part length-prefixed
    so that no two different lists give the same input."""
    h = hashlib.sha256()
    for rel, data in sorted(files):
        name = rel.encode("utf-8")
        h.update(b"%d:" % len(name) + name + b"%d:" % len(data))
        h.update(data)
    return h.hexdigest()


def _hashed_files(root: str) -> list[tuple[str, bytes]]:
    """(relative path, bytes) of adapter.yaml and every logic/*.star."""
    names = [SPEC_FILE]
    logic = os.path.join(root, LOGIC_DIR)
    if os.path.isdir(logic):
        names += [f"{LOGIC_DIR}/{n}" for n in sorted(os.listdir(logic)) if n.endswith(".star")]
    return [(rel, _read(os.path.join(root, *rel.split("/")))) for rel in names]


def tree_hash(root: str) -> str:
    """The hash of every file under root but DEFINITION_HASH (a draft's content: validation
    holds for exactly this content, fixture included)."""
    return hash_files([(rel, _read(path)) for rel, path, link in walk(root)
                       if not link and os.path.isfile(path) and rel != HASH_FILE])


def _read(path: str) -> bytes:
    with open(path, "rb") as fh:
        return fh.read()


def definition_hash(root: str) -> str:
    """The hash of a definition: adapter.yaml and logic/*.star; the fixture is excluded, it
    does not affect builds."""
    return hash_files(_hashed_files(root))


def read_definition(root: str, max_mb: float = MAX_DEFINITION_MB) -> StoredDefinition:
    """The definition in `root`; SpecError listing every layout problem, or a file of
    adapter.yaml or logic/ that is not UTF-8."""
    root = os.path.abspath(root)
    if not os.path.isdir(root):
        raise SpecError([f"no definition directory {root}"])
    problems = layout_problems(root, max_mb)
    if problems:
        raise SpecError(problems)
    files = _hashed_files(root)
    texts = {}
    for rel, data in files:
        try:
            texts[rel] = data.decode("utf-8")
        except UnicodeDecodeError:
            problems.append(f"{rel} is not UTF-8 text")
    if problems:
        raise SpecError(problems)
    recorded = None
    if os.path.isfile(os.path.join(root, HASH_FILE)):
        with open(os.path.join(root, HASH_FILE), encoding="ascii") as fh:
            recorded = fh.read().strip()
    logic = {rel.removeprefix(LOGIC_DIR + "/"): text for rel, text in texts.items()
             if rel != SPEC_FILE}
    return StoredDefinition(root=root, spec_text=texts[SPEC_FILE], logic=FrozenMap(logic),
                            definition_hash=hash_files(files), recorded_hash=recorded)
