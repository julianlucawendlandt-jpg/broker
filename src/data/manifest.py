"""Layer 1: parse, validate and fingerprint a dataset manifest.

A manifest is a TOML file. Paths in it are relative to its folder. Tables:

    [dataset]       id, adapter
    [params]        adapter parameters
    [annotation]    role -> path (or {path, checksum})
    [[replicates]]  id, kind, optional parent, files = [{path, channel?, checksum?}, ...]
    [analysis]      AnalysisSpec overrides plus `hypotheses`
"""
from __future__ import annotations

import hashlib
import os
import tomllib
from collections.abc import Iterable, Mapping

from core.types import content_hash

from .contracts import REPLICATE_KINDS, FileDecl, Manifest, ManifestError, ReplicateDecl

TABLES = ("dataset", "params", "annotation", "replicates", "analysis")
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
    for table in ("params", "annotation", "analysis"):
        if not isinstance(raw.get(table, {}), Mapping):
            problems.append(f"[{table}] is not a table")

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


def fingerprint(raw: Mapping, digests: Mapping[str, str]) -> str:
    """content_hash of the raw manifest (paths as written) together with every file's digest.

    Independent of where the folder lies and of comments or whitespace in the manifest."""
    return content_hash({"manifest": dict(raw), "files": dict(digests)})


def _decl(root: str, entry: Mapping) -> FileDecl:
    rel = str(entry["path"])
    return FileDecl(path=os.path.abspath(os.path.join(root, rel)), relpath=rel,
                    channel=str(entry.get("channel", "main")),
                    checksum=entry.get("checksum"))


def load(path: str, known_adapters: Iterable[str] | None = None) -> Manifest:
    """The Manifest with absolute paths; ManifestError listing every problem.

    `known_adapters` defaults to the adapter registry (`data.adapters.base.known()`). The
    registry is imported here, not at module level, so that this Layer-1 module has no
    import-time dependency on Layer 2 (docs/DATA_SPEC_CHANGES.md, DS-02)."""
    path = os.path.abspath(path)
    root = os.path.dirname(path)
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError as err:
        raise ManifestError([f"cannot read manifest {path}: {err}"]) from None
    raw = parse(text)
    if known_adapters is None:
        from .adapters import base
        known_adapters = base.known()
    problems = validate(raw, root, known_adapters)
    if problems:
        raise ManifestError(problems)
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
    return Manifest(dataset_id=str(raw["dataset"]["id"]), adapter=str(raw["dataset"]["adapter"]),
                    params=dict(raw.get("params", {})), annotation=annotation,
                    replicates=replicates, analysis=dict(raw.get("analysis", {})), root=root,
                    digests=digests, fingerprint=fingerprint(raw, digests))

