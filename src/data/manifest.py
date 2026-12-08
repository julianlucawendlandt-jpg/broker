"""Layer 1: parse, validate and fingerprint a dataset manifest.

A manifest is a TOML file. Paths in it are relative to its folder. Tables:

    [dataset]       id, adapter, optional adapter_version (X.Y.Z; stored adapters)
    [params]        adapter (loader) parameters; feature params are still accepted here, with
                    the dataset warning FEATURE_PARAM_IN_PARAMS (separation spec 5.2)
    [annotation]    role -> path (or {path, checksum})
    [[replicates]]  id, kind, optional parent, files = [{path, channel?, checksum?}, ...]
    [features]      optional: spec, version, learned_sets and the subtable params (the feature
                    selection, separation spec 5.3)
    [analysis]      AnalysisSpec overrides plus `hypotheses`
"""
from __future__ import annotations

import hashlib
import os
import tomllib
from collections.abc import Iterable, Mapping

from core.types import content_hash

from .contracts import (REPLICATE_KINDS, VERSION, FileDecl, Manifest, ManifestError,
                        ReplicateDecl, UnknownAdapter)

TABLES = ("dataset", "params", "annotation", "replicates", "features", "analysis")
FEATURE_KEYS = ("spec", "version", "learned_sets", "params")
CHUNK = 1 << 20


def parse(text: str) -> dict:
    """The raw mapping; ManifestError on invalid TOML."""
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as err:
        raise ManifestError([f"invalid TOML: {err}"]) from None


def file_digest(path: str) -> str:
    """BLAKE2b-128 hex of the file's bytes, read in chunks."""
    h = hashlib.blake2b(digest_size=16)
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def _file_entries(raw: Mapping) -> list[tuple[str, Mapping]]:
    """(where, entry) for every declared file; an entry is a mapping with at least `path`."""
    out = []
    for role, entry in dict(raw.get("annotation", {})).items():
        out.append((f"annotation {role!r}", entry if isinstance(entry, Mapping)
                    else {"path": entry}))
    for k, rep in enumerate(raw.get("replicates", []) or []):
        if not isinstance(rep, Mapping):
            continue
        for f in rep.get("files", []) or []:
            out.append((f"replicate {rep.get('id', k)!r}",
                        f if isinstance(f, Mapping) else {"path": f}))
    return out


def file_paths(raw: Mapping) -> list[str]:
    """The path of every declared file, as written, in declaration order (the [annotation]
    entries, then the files of each replicate); entries without a string path are left out
    (`validate` reports them)."""
    return [rel for _, entry in _file_entries(raw)
            if isinstance(rel := entry.get("path"), str) and rel]


def validate(raw: Mapping, root: str, known_adapters: Iterable[str]) -> list[str]:
    """Every problem of the raw manifest (empty if none)."""
    problems: list[str] = []
    for table in raw:
        if table not in TABLES:
            problems.append(f"unknown top-level table [{table}]")
    dataset = raw.get("dataset", {})
    if not isinstance(dataset, Mapping) or not dataset.get("id"):
        problems.append("missing [dataset] id")
    adapter = dataset.get("adapter") if isinstance(dataset, Mapping) else None
    known = sorted(known_adapters)
    if not adapter:
        problems.append("missing [dataset] adapter")
    elif adapter not in known:
        problems.append(f"unknown adapter {adapter!r} (known: {', '.join(known)})")
    version = dataset.get("adapter_version") if isinstance(dataset, Mapping) else None
    if version is not None and not (isinstance(version, str) and VERSION.match(version)):
        problems.append(f"[dataset] adapter_version {version!r} is not a version X.Y.Z")
    for table in ("params", "annotation", "analysis", "features"):
        if not isinstance(raw.get(table, {}), Mapping):
            problems.append(f"[{table}] is not a table")
    problems += features_problems(raw.get("features", {}))

    reps = raw.get("replicates", [])
    if not isinstance(reps, list) or not reps:
        problems.append("no [[replicates]]")
        reps = []
    reps = [r for r in reps if isinstance(r, Mapping)]
    ids = [r.get("id") for r in reps]
    for rid in sorted({i for i in ids if ids.count(i) > 1}, key=str):
        problems.append(f"duplicate replicate id {rid!r}")
    kinds = {r.get("id"): r.get("kind") for r in reps}
    for r in reps:
        rid, kind, parent = r.get("id"), r.get("kind"), r.get("parent")
        if not rid:
            problems.append("replicate without an id")
        if kind not in REPLICATE_KINDS:
            problems.append(f"replicate {rid!r}: kind {kind!r} not in {REPLICATE_KINDS}")
        elif kind == "PSEUDO" and not parent:
            problems.append(f"replicate {rid!r}: PSEUDO without a parent")
        elif kind == "PSEUDO" and kinds.get(parent) != "INDEPENDENT":
            problems.append(f"replicate {rid!r}: parent {parent!r} is not an INDEPENDENT "
                            "replicate")
        if not r.get("files"):
            problems.append(f"replicate {rid!r}: no files")

    for where, entry in _file_entries(raw):
        rel = entry.get("path")
        if not isinstance(rel, str) or not rel:
            problems.append(f"{where}: file without a path")
            continue
        path = os.path.join(root, rel)
        if not os.path.isfile(path):
            problems.append(f"{where}: missing file {rel!r}")
        elif entry.get("checksum") and file_digest(path) != str(entry["checksum"]).lower():
            problems.append(f"{where}: checksum mismatch for {rel!r}")
    return problems


def features_problems(table: object) -> list[str]:
    """Every problem of the [features] table (empty if none, or if it is not a table)."""
    if not isinstance(table, Mapping):
        return []
    out = [f"[features] {k!r} is not a key (keys: {', '.join(FEATURE_KEYS)})"
           for k in table if k not in FEATURE_KEYS]
    spec = table.get("spec")
    if spec is not None and not (isinstance(spec, str) and spec):
        out.append("[features] spec must be a feature spec name")
    version = table.get("version")
    if version is not None and not (isinstance(version, str) and VERSION.match(version)):
        out.append(f"[features] version {version!r} is not a version X.Y.Z")
    sets = table.get("learned_sets", [])
    if not (isinstance(sets, list) and all(isinstance(x, str) and x for x in sets)):
        out.append("[features] learned_sets must be a list of learned set ids")
    if not isinstance(table.get("params", {}), Mapping):
        out.append("[features.params] is not a table")
    return out


def fingerprint(raw: Mapping, digests: Mapping[str, str],
                stored: tuple[str, str, str] | None = None) -> str:
    """content_hash of the raw manifest (paths as written) together with every file's digest
    and, for a stored adapter, its (name, version, definition_hash).

    Independent of where the folder lies and of comments or whitespace in the manifest."""
    content = {"manifest": dict(raw), "files": dict(digests)}
    if stored is not None:
        content["adapter"] = list(stored)
    return content_hash(content)


def _decl(root: str, entry: Mapping) -> FileDecl:
    rel = str(entry["path"])
    return FileDecl(path=os.path.abspath(os.path.join(root, rel)), relpath=rel,
                    channel=str(entry.get("channel", "main")),
                    checksum=entry.get("checksum"))


def load(path: str, known_adapters: Iterable[str] | None = None) -> Manifest:
    """The Manifest with absolute paths; ManifestError listing every problem.

    `known_adapters` defaults to the adapter registry (`data.adapters.base.known()`). The
    registry is imported here, not at module level, so that this Layer-1 module has no
    import-time dependency on Layer 2 (docs/DATA_SPEC_CHANGES.md, DS-02). With the registry,
    the adapter is resolved now: a stored adapter's version (the pinned one, else the latest)
    and definition_hash enter the fingerprint, and the build uses that version
    (docs/ADAPTER_BUILDER_SPEC_CHANGES.md)."""
    path = os.path.abspath(path)
    root = os.path.dirname(path)
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError as err:
        raise ManifestError([f"cannot read manifest {path}: {err}"]) from None
    raw = parse(text)
    base = None
    if known_adapters is None:
        from .adapters import base
        known_adapters = base.known()
    problems = validate(raw, root, known_adapters)
    if problems:
        raise ManifestError(problems)
    name = str(raw["dataset"]["adapter"])
    pinned = raw["dataset"].get("adapter_version")
    version, stored = pinned, None
    if base is not None:
        try:
            adapter = base.get(name, pinned)
        except UnknownAdapter as err:
            raise ManifestError([str(err)]) from None
        if getattr(adapter, "kind", None) == "stored":
            version = adapter.version
            stored = (name, version, adapter.definition_hash)
    entries = [e for _, e in _file_entries(raw)]
    digests = {str(e["path"]): file_digest(os.path.join(root, str(e["path"])))
               for e in entries}
    annotation = {role: _decl(root, e if isinstance(e, Mapping) else {"path": e})
                  for role, e in dict(raw.get("annotation", {})).items()}
    replicates = tuple(
        ReplicateDecl(id=str(r["id"]), kind=str(r["kind"]), parent=r.get("parent"),
                      files=tuple(_decl(root, f if isinstance(f, Mapping) else {"path": f})
                                  for f in r["files"]))
        for r in raw["replicates"])
    return Manifest(dataset_id=str(raw["dataset"]["id"]), adapter=name,
                    params=dict(raw.get("params", {})), annotation=annotation,
                    replicates=replicates, analysis=dict(raw.get("analysis", {})), root=root,
                    features=dict(raw.get("features", {})),
                    digests=digests, fingerprint=fingerprint(raw, digests, stored),
                    adapter_version=version, adapter_pinned=pinned is not None)

