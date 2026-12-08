"""A stored adapter's or feature spec's directory (section 3.1, separation spec 8.2): the
layout rules, reading it, and its hash.

An adapter:

    adapter.yaml          the contract
    logic/*.star          Starlark modules named in adapter.yaml (optional)
    fixture/manifest.toml a small dataset for conformance, with its files
    learned/<f>.json      learned features of the applied discovery run (optional; written by
                          discovery on drafts, removed by DS-24: v1 drafts only), and
                          learned/_runs/<run>/units.u64 and run.json
    DEFINITION_HASH       written on publish

A feature spec (a directory holding featurespec.yaml and no adapter.yaml):

    featurespec.yaml      the feature spec
    logic/*.star          Starlark modules named in featurespec.yaml (optional)
    fixture.json          {"adapter_version": "X.Y.Z"}: the adapter whose fixture validates it
    DEFINITION_HASH       written on publish

Every path segment matches NAME_SEGMENT; no symlinks, no "..", no absolute paths; at most
`max_mb` MB in all, of which adapter.yaml and logic/ at most spec.MAX_SPEC_BYTES.
"""
from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field

from core.types import FrozenMap

from .errors import SpecError
from .spec import LEARNED_FILE, LOGIC_FILE, MAX_SPEC_BYTES, RUN_ID

SPEC_FILE = "adapter.yaml"
FEATURESPEC_FILE = "featurespec.yaml"
FIXTURE_FILE = "fixture.json"
LOGIC_DIR = "logic"
FIXTURE_DIR = "fixture"
LEARNED_DIR = "learned"
RUNS_DIR = "learned/_runs"
UNITS_FILE = "units.u64"
RUN_FILE = "run.json"
HASH_FILE = "DEFINITION_HASH"
FIXTURE_MANIFEST = "manifest.toml"
TOP_LEVEL = (SPEC_FILE, LOGIC_DIR, FIXTURE_DIR, LEARNED_DIR, HASH_FILE)
FEATURESPEC_TOP_LEVEL = (FEATURESPEC_FILE, LOGIC_DIR, FIXTURE_FILE, HASH_FILE)
NAME_SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\Z")
MAX_DEFINITION_MB = 50.0


@dataclass(frozen=True)
class StoredDefinition:
    """The files of a definition directory that builds read, and its hashes."""
    root: str                       # absolute path of the directory
    spec_text: str                  # adapter.yaml
    logic: Mapping                  # file name under logic/ -> text
    definition_hash: str            # of adapter.yaml, logic/ and learned/ as they are now
    recorded_hash: str | None       # DEFINITION_HASH, if written
    learned: Mapping = field(default_factory=FrozenMap)  # "learned/..." -> bytes
    spec_file: str = SPEC_FILE      # adapter.yaml, or featurespec.yaml for a feature spec

    @property
    def is_featurespec(self) -> bool:
        return self.spec_file == FEATURESPEC_FILE

    @property
    def fixture(self) -> str:
        return os.path.join(self.root, FIXTURE_DIR)

    @property
    def fixture_manifest(self) -> str:
        return os.path.join(self.root, FIXTURE_DIR, FIXTURE_MANIFEST)


def spec_file_of(root: str) -> str:
    """featurespec.yaml for a feature spec's directory (it has one and no adapter.yaml), else
    adapter.yaml."""
    if (os.path.isfile(os.path.join(root, FEATURESPEC_FILE))
            and not os.path.exists(os.path.join(root, SPEC_FILE))):
        return FEATURESPEC_FILE
    return SPEC_FILE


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


def _learned_problems(rel: str, is_dir: bool) -> list[str]:
    """Why a path under learned/ is not one of: learned/<feature>.json, learned/_runs/<run>/
    holding units.u64 and run.json."""
    if is_dir:
        parts = rel.split("/")
        ok = rel in (LEARNED_DIR, RUNS_DIR) or (len(parts) == 3 and rel.startswith(RUNS_DIR + "/")
                                               and RUN_ID.match(parts[2]) is not None)
    else:
        parts = rel.split("/")
        ok = LEARNED_FILE.match(rel) is not None or (
            len(parts) == 4 and rel.startswith(RUNS_DIR + "/") and RUN_ID.match(parts[2])
            is not None and parts[3] in (UNITS_FILE, RUN_FILE))
    return [] if ok else [f"{rel!r}: learned/ holds only <feature>.json and "
                          f"_runs/<run id>/{UNITS_FILE}, {RUN_FILE}"]


def layout_problems(root: str, max_mb: float = MAX_DEFINITION_MB) -> list[str]:
    """Every way the directory breaks the layout rules (empty if none)."""
    if spec_file_of(root) == FEATURESPEC_FILE:
        return _featurespec_layout_problems(root, max_mb)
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
        if top == LEARNED_DIR:
            problems += _learned_problems(rel, os.path.isdir(path))
        if os.path.isdir(path):
            if top not in (FIXTURE_DIR, LEARNED_DIR) and rel != LOGIC_DIR:
                problems.append(f"{rel!r}: only fixture/ and learned/ may hold directories")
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


def _featurespec_layout_problems(root: str, max_mb: float) -> list[str]:
    problems: list[str] = []
    total = spec_bytes = 0
    for rel, path, link in walk(root):
        problems += path_problems(rel)
        if link:
            problems.append(f"{rel!r} is a symbolic link")
            continue
        top = rel.split("/")[0]
        if top not in FEATURESPEC_TOP_LEVEL:
            problems.append(f"{rel!r} is not part of a feature spec (allowed: "
                            f"{', '.join(FEATURESPEC_TOP_LEVEL)})")
        if os.path.isdir(path):
            if rel != LOGIC_DIR:
                problems.append(f"{rel!r}: only logic/ may be a directory")
            continue
        size = os.path.getsize(path)
        total += size
        if rel == FEATURESPEC_FILE or top == LOGIC_DIR:
            spec_bytes += size
        if top == LOGIC_DIR and not LOGIC_FILE.match(rel.removeprefix(LOGIC_DIR + "/")):
            problems.append(f"{rel!r}: logic/ holds only .star files")
    for required in (FEATURESPEC_FILE, FIXTURE_FILE):
        if not os.path.isfile(os.path.join(root, required)):
            problems.append(f"missing {required}")
    if spec_bytes > MAX_SPEC_BYTES:
        problems.append(f"featurespec.yaml and logic/ hold {spec_bytes} bytes; the limit is "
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


def _learned_files(root: str) -> list[tuple[str, bytes]]:
    """(relative path, bytes) of every file under learned/."""
    folder = os.path.join(root, LEARNED_DIR)
    if not os.path.isdir(folder):
        return []
    return [(f"{LEARNED_DIR}/{rel}", _read(path)) for rel, path, link in walk(folder)
            if not link and os.path.isfile(path)]


def _hashed(rel: str) -> bool:
    """Whether a learned/ file enters the definition hash: the learned feature files and the
    run's units (its run.json records how the run went, not what a build computes)."""
    return LEARNED_FILE.match(rel) is not None or rel.endswith("/" + UNITS_FILE)


def _hashed_files(root: str) -> list[tuple[str, bytes]]:
    """(relative path, bytes) of adapter.yaml (featurespec.yaml), every logic/*.star and the
    hashed learned/ files."""
    spec_file = spec_file_of(root)
    names = [spec_file]
    logic = os.path.join(root, LOGIC_DIR)
    if os.path.isdir(logic):
        names += [f"{LOGIC_DIR}/{n}" for n in sorted(os.listdir(logic)) if n.endswith(".star")]
    texts = [(rel, _read(os.path.join(root, *rel.split("/")))) for rel in names]
    if spec_file == FEATURESPEC_FILE:
        return texts
    return texts + [(rel, data) for rel, data in _learned_files(root) if _hashed(rel)]


def tree_hash(root: str) -> str:
    """The hash of every file under root but DEFINITION_HASH (a draft's content: validation
    holds for exactly this content, fixture included)."""
    return hash_files([(rel, _read(path)) for rel, path, link in walk(root)
                       if not link and os.path.isfile(path) and rel != HASH_FILE])


def _read(path: str) -> bytes:
    with open(path, "rb") as fh:
        return fh.read()


def definition_hash(root: str) -> str:
    """The hash of a definition: adapter.yaml, logic/*.star, learned/*.json and the learned
    unit sets (a feature spec: featurespec.yaml and logic/*.star); the fixture is excluded,
    it does not affect builds."""
    return hash_files(_hashed_files(root))


def read_definition(root: str, max_mb: float = MAX_DEFINITION_MB) -> StoredDefinition:
    """The definition in `root` (an adapter's, or a feature spec's); SpecError listing every
    layout problem, or a file of adapter.yaml (featurespec.yaml) or logic/ that is not
    UTF-8."""
    root = os.path.abspath(root)
    if not os.path.isdir(root):
        raise SpecError([f"no definition directory {root}"])
    problems = layout_problems(root, max_mb)
    if problems:
        raise SpecError(problems)
    files = _hashed_files(root)
    texts = {}
    for rel, data in files:
        if rel.startswith(LEARNED_DIR + "/"):
            continue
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
    spec_file = spec_file_of(root)
    logic = {rel.removeprefix(LOGIC_DIR + "/"): text for rel, text in texts.items()
             if rel != spec_file}
    return StoredDefinition(root=root, spec_text=texts[spec_file], logic=FrozenMap(logic),
                            definition_hash=hash_files(files), recorded_hash=recorded,
                            learned=FrozenMap(dict(_learned_files(root))
                                              if spec_file == SPEC_FILE else {}),
                            spec_file=spec_file)
