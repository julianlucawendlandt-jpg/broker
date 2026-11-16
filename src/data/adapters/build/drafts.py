"""`DraftRepository`: editable adapter definitions under `<home>/.drafts/` (section 8).

A draft is a definition directory `<id>/` (the layout of utils.definition) with its metadata
beside it in `<id>.json`, the last finished validation in `<id>.validation.json` and its
discovery data and runs in `<id>.discovery/` (build.discover), so the directory itself holds
nothing but the definition. Every write replaces a file atomically, under
the repository's lock; publishing (build.publish.publish_draft) takes the same lock, so the
content it checks against the last validation is the content it copies.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import secrets
import shutil
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from ..load.repository import AdapterRepository
from ..utils import spec as s
from ..utils.definition import (FIXTURE_DIR, FIXTURE_MANIFEST, HASH_FILE, LEARNED_DIR,
                                LOGIC_DIR, SPEC_FILE,
                                layout_problems, path_problems, read_definition, tree_hash,
                                walk)
from ..utils.discovered import STALE_DISCOVERY, canonical_json, definition_problems
from ..utils.discovery import DiscoveryError
from ..utils.errors import AdapterExists, DraftNotFound, SpecError

DRAFTS = ".drafts"
DISCOVERY_SUFFIX = ".discovery"
DATA_DIR = "data"                   # <id>.discovery/data: the discovery data
DATA_SUMMARY = "data.json"          # <id>.discovery/data.json: its data_summary
OWNED = re.compile(r"(learned|discovery_data)(/|\Z)")      # written by discovery only
DRAFT_ID = re.compile(r"[0-9a-f]{16}\Z")
EDITABLE = re.compile(r"(adapter\.yaml|logic/[A-Za-z0-9_][A-Za-z0-9_.-]*\.star)\Z")
TEMPLATE = """\
# A new stored adapter. Declare how count files are read, what a unit is and which features
# the analysis tests; logic/*.star files hold per-unit logic (see the adapter builder spec).
spec_version: 1
name: {name}
version: {version}
description: Describe the assay.
unit: one unit
positions: the positions of a unit, in order

inputs:
  counts:
    format: csv
    layout: wide
    unit_field: key
    unit_column: unit
    position_columns: digits

units:
  id: {{hash: {{of: key, purpose: id}}}}
  group: {{hash_buckets: {{of: key, purpose: group, n: 20}}}}
  length: n_positions
  anchor: 0

analysis_defaults:
  baseline_covariates: [position]

features:
  - name: position
    role: covariate
    source: {{position_index: {{}}}}
    encode: {{categorical: {{}}}}
    doc: The position.

catalog: []
"""


def _now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="milliseconds")


def discovery_dir(draft_dir: str) -> str:
    """Where a draft's discovery data and runs live: beside its definition directory."""
    return os.path.normpath(draft_dir) + DISCOVERY_SUFFIX


def data_dir(draft_dir: str) -> str:
    return os.path.join(discovery_dir(draft_dir), DATA_DIR)


def data_summary(draft_dir: str) -> dict[str, Any] | None:
    """{sha256, n_files, bytes} of the draft's discovery data (sha256 of the canonical JSON of
    [relative path, file sha256] of every file, sorted); None without discovery data. Computed
    once after an upload and kept in data.json."""
    root = data_dir(draft_dir)
    if not os.path.isfile(os.path.join(root, FIXTURE_MANIFEST)):
        return None
    cache = os.path.join(discovery_dir(draft_dir), DATA_SUMMARY)
    if os.path.isfile(cache):
        with open(cache, encoding="utf-8") as fh:
            return json.load(fh)
    files = []
    for rel, path, link in walk(root):
        if not link and os.path.isfile(path):
            with open(path, "rb") as fh:
                files.append((rel, hashlib.file_digest(fh, "sha256").hexdigest(),
                              os.path.getsize(path)))
    found = {"sha256": hashlib.sha256(canonical_json([[rel, d] for rel, d, _ in files]))
             .hexdigest(), "n_files": len(files), "bytes": sum(n for _, _, n in files)}
    _write_atomic(cache, json.dumps(found).encode("utf-8"))
    return found


def forget_data_summary(draft_dir: str) -> None:
    """Drop the kept data_summary (before the discovery data change)."""
    cache = os.path.join(discovery_dir(draft_dir), DATA_SUMMARY)
    if os.path.exists(cache):
        os.remove(cache)


def applied_discovery(text: str, problems: Sequence[str]) -> dict[str, Any] | None:
    """{run, applied_keys, stale} of adapter.yaml's discovery block (stale: V-13 fails); None
    without a readable block."""
    try:
        data = s.load_yaml(text)
    except SpecError:
        return None
    block = data.get("discovery") if isinstance(data, dict) else None
    if not isinstance(block, dict):
        return None
    applied = block.get("applied")
    keys = applied.get("keys") if isinstance(applied, dict) else None
    return {"run": block.get("run") if isinstance(block.get("run"), str) else None,
            "applied_keys": [k for k in keys if isinstance(k, str)]
            if isinstance(keys, list) else [],
            "stale": any(p.startswith(STALE_DISCOVERY + ":") for p in problems)}


def _write_atomic(path: str, data: bytes) -> None:
    tmp = f"{path}.{secrets.token_hex(4)}.tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)


@dataclass(frozen=True)
class Draft:
    id: str
    name: str
    version: str
    base: tuple[str, str] | None        # the published (name, version) it was copied from
    created_at: str
    updated_at: str
    files: tuple[tuple[str, int], ...]   # (relative path, size), sorted
    content_hash: str                   # utils.definition.tree_hash
    last_validation: Mapping | None     # {job_id, content_hash, ok, finished_at}
    problems: tuple[str, ...]           # layout and fast checks (V-01 .. V-05) of the files now
    discovery_data: Mapping | None = None   # data_summary of the discovery data
    discovery: Mapping | None = None        # applied_discovery


def fast_problems(root: str, name: str, version: str, reserved: Sequence[str]) -> list[str]:
    """The layout problems and the fast checks V-01 .. V-05 and V-10 .. V-16 of a definition
    directory, and a name or version in adapter.yaml other than the draft's (empty if none)."""
    problems = layout_problems(root)
    spec_path = os.path.join(root, SPEC_FILE)
    if not os.path.isfile(spec_path):
        return problems
    try:
        with open(spec_path, encoding="utf-8") as fh:
            text = fh.read()
        logic = os.path.join(root, LOGIC_DIR)
        files = set(os.listdir(logic)) if os.path.isdir(logic) else set()
        spec = s.check(text, logic_files=files, reserved=reserved)
    except UnicodeDecodeError:
        return [*problems, f"{SPEC_FILE} is not UTF-8 text"]
    except SpecError as err:
        return [*problems, *err.problems]
    if not problems:
        try:
            problems = definition_problems(read_definition(root), spec)
        except SpecError as err:                    # logic/ that is not UTF-8
            problems = list(err.problems)
    return problems + [f"{key}: {got!r} is not the draft's {key} {want!r}"
                       for key, got, want in (("name", spec.name, name),
                                              ("version", spec.version, version))
                       if got != want]


class DraftRepository:
    """The drafts under `<home>/.drafts/`. `reserved`: the built-in adapter names."""

    def __init__(self, home: str, reserved: Sequence[str] = ()):
        self.home = os.path.abspath(home)
        self.root = os.path.join(self.home, DRAFTS)
        self.reserved = tuple(reserved)
        self.lock = threading.RLock()
        os.makedirs(self.root, exist_ok=True)

    # --- paths and metadata --------------------------------------------------------------------

    def path(self, draft_id: str) -> str:
        """The definition directory of a draft; DraftNotFound if there is no such draft."""
        if not (DRAFT_ID.match(draft_id) and os.path.isfile(self._meta_path(draft_id))
                and os.path.isdir(os.path.join(self.root, draft_id))):
            raise DraftNotFound(f"no draft {draft_id!r}")
        return os.path.join(self.root, draft_id)

    def _meta_path(self, draft_id: str) -> str:
        return os.path.join(self.root, f"{draft_id}.json")

    def _validation_path(self, draft_id: str) -> str:
        return os.path.join(self.root, f"{draft_id}.validation.json")

    def _meta(self, draft_id: str) -> dict:
        with open(self._meta_path(draft_id), encoding="utf-8") as fh:
            return json.load(fh)

    def _save_meta(self, draft_id: str, meta: Mapping) -> None:
        _write_atomic(self._meta_path(draft_id),
                      json.dumps(dict(meta), indent=1, sort_keys=True).encode("utf-8"))

    def _touch(self, draft_id: str) -> None:
        self._save_meta(draft_id, {**self._meta(draft_id), "updated_at": _now()})

    @contextmanager
    def staging(self) -> Iterator[str]:
        """A fresh directory beside the drafts ("." names are never drafts), removed after."""
        tmp = os.path.join(self.root, f".tmp-{secrets.token_hex(8)}")
        os.makedirs(tmp)
        try:
            yield tmp
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    # --- reading -------------------------------------------------------------------------------

    def get(self, draft_id: str) -> Draft:
        with self.lock:
            root = self.path(draft_id)
            meta = self._meta(draft_id)
            files = tuple((rel, os.path.getsize(p)) for rel, p, link in walk(root)
                          if not link and os.path.isfile(p))
            base = meta.get("base")
            problems = tuple(fast_problems(root, meta["name"], meta["version"], self.reserved))
            try:
                with open(os.path.join(root, SPEC_FILE), encoding="utf-8") as fh:
                    applied = applied_discovery(fh.read(), problems)
            except (OSError, UnicodeDecodeError):
                applied = None
            return Draft(id=draft_id, name=meta["name"], version=meta["version"],
                         base=None if base is None else (base[0], base[1]),
                         created_at=meta["created_at"], updated_at=meta["updated_at"],
                         files=files, content_hash=tree_hash(root),
                         last_validation=self.last_validation(draft_id), problems=problems,
                         discovery_data=data_summary(root), discovery=applied)

    def list(self) -> list[Draft]:
        """Every draft, oldest first."""
        with self.lock:
            ids = [n[:-5] for n in os.listdir(self.root)
                   if n.endswith(".json") and DRAFT_ID.match(n[:-5])
                   and os.path.isdir(os.path.join(self.root, n[:-5]))]
            return sorted((self.get(i) for i in ids), key=lambda d: (d.created_at, d.id))

    def read_file(self, draft_id: str, relpath: str) -> str:
        """The text of adapter.yaml or a logic file; DraftNotFound if it does not exist."""
        path = os.path.join(self.path(draft_id), *self._editable(relpath).split("/"))
        try:
            with open(path, encoding="utf-8") as fh:
                return fh.read()
        except FileNotFoundError:
            raise DraftNotFound(f"draft {draft_id} has no file {relpath!r}") from None
        except UnicodeDecodeError:
            raise SpecError([f"{relpath} is not UTF-8 text"]) from None

    # --- writing -------------------------------------------------------------------------------

    def create(self, name: str, version: str, base: tuple[str, str] | None = None, *,
               store: AdapterRepository) -> Draft:
        """A new draft: a copy of the published `base` (adapter.yaml's name and version
        rewritten), or the minimal template. SpecError for a malformed name or version;
        AdapterExists for a built-in name or a published (name, version)."""
        self._check_free(name, version, store)
        source = None if base is None else store.open(*base)
        with self.lock, self.staging() as tmp:
            draft_id = secrets.token_hex(8)
            folder = os.path.join(tmp, "draft")
            if source is None:
                os.makedirs(os.path.join(folder, FIXTURE_DIR))
                text = TEMPLATE.format(name=name, version=version)
            else:
                shutil.copytree(source.root, folder,
                                ignore=lambda d, names: [HASH_FILE] if d == source.root else [])
                text = _renamed(source.spec_text, name, version)
            with open(os.path.join(folder, SPEC_FILE), "w", encoding="utf-8",
                      newline="\n") as fh:
                fh.write(text)
            return self._adopt(folder, draft_id, name, version, base)

    def _check_free(self, name: str, version: str, store: AdapterRepository) -> None:
        """SpecError for a malformed name or version; AdapterExists for a built-in name or a
        published (name, version)."""
        problems = []
        if not (isinstance(name, str) and s.NAME.match(name)):
            problems.append(f"name {name!r} does not match {s.NAME.pattern}")
        if not (isinstance(version, str) and s.VERSION.match(version)):
            problems.append(f"version {version!r} is not X.Y.Z")
        if problems:
            raise SpecError(problems)
        if name in self.reserved:
            raise AdapterExists(name, "(built-in)")
        if any(r.version == version for r in store.versions(name)):
            raise AdapterExists(name, version)

    def rename(self, draft_id: str, name: str, version: str, *,
               store: AdapterRepository) -> Draft:
        """Give the draft another name and version: adapter.yaml's top-level `name:` and
        `version:` rewritten (as `create` does for a copy) and the draft's record. Errors as
        `create`'s; DraftNotFound for an unknown draft. Discovery is not affected: the data
        contract holds neither."""
        self._check_free(name, version, store)
        with self.lock:
            path = os.path.join(self.path(draft_id), SPEC_FILE)
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            _write_atomic(path, _renamed(text, name, version).encode("utf-8"))
            self._save_meta(draft_id, {**self._meta(draft_id), "name": name, "version": version,
                                       "updated_at": _now()})
            return self.get(draft_id)

    def adopt(self, folder: str, name: str, version: str) -> Draft:
        """Move a definition directory (on the same volume) in as a new draft."""
        with self.lock:
            return self._adopt(folder, secrets.token_hex(8), name, version, None)

    def _adopt(self, folder: str, draft_id: str, name: str, version: str,
               base: tuple[str, str] | None) -> Draft:
        os.replace(folder, os.path.join(self.root, draft_id))
        now = _now()
        self._save_meta(draft_id, {"name": name, "version": version,
                                   "base": None if base is None else list(base),
                                   "created_at": now, "updated_at": now})
        return self.get(draft_id)

    @staticmethod
    def _editable(relpath: str) -> str:
        if isinstance(relpath, str) and OWNED.match(relpath):
            raise DiscoveryError("FILE_OWNED_BY_DISCOVERY", [
                f"{relpath!r}: discovery writes this; apply or clear a discovery run instead"])
        if not (isinstance(relpath, str) and EDITABLE.match(relpath)):
            raise SpecError([f"{relpath!r}: only {SPEC_FILE} and {LOGIC_DIR}/<name>.star can be "
                             "edited"])
        return relpath

    def write_file(self, draft_id: str, relpath: str, text: str) -> Draft:
        """Store adapter.yaml or a logic file (whatever its problems; `Draft.problems` lists
        them). SpecError for another path or for adapter.yaml and logic/ above the size limit."""
        rel = self._editable(relpath)
        data = text.encode("utf-8")
        with self.lock:
            root = self.path(draft_id)
            path = os.path.join(root, *rel.split("/"))
            others = sum(os.path.getsize(p) for r, p, link in walk(root)
                         if not link and os.path.isfile(p) and r != rel
                         and (r == SPEC_FILE or r.startswith(LOGIC_DIR + "/")))
            if others + len(data) > s.MAX_SPEC_BYTES:
                raise SpecError([f"adapter.yaml and logic/ would hold {others + len(data)} "
                                 f"bytes; the limit is {s.MAX_SPEC_BYTES}"])
            os.makedirs(os.path.dirname(path), exist_ok=True)
            _write_atomic(path, data)
            self._touch(draft_id)
            return self.get(draft_id)

    def delete_file(self, draft_id: str, relpath: str) -> Draft:
        """Remove a logic file; SpecError for adapter.yaml, DraftNotFound if it does not exist."""
        rel = self._editable(relpath)
        if rel == SPEC_FILE:
            raise SpecError([f"{SPEC_FILE} cannot be deleted"])
        with self.lock:
            path = os.path.join(self.path(draft_id), *rel.split("/"))
            if not os.path.isfile(path):
                raise DraftNotFound(f"draft {draft_id} has no file {relpath!r}")
            os.remove(path)
            self._touch(draft_id)
            return self.get(draft_id)

    def replace_fixture(self, draft_id: str, files: Sequence[tuple[str, bytes]]) -> Draft:
        """Replace fixture/ by the files ((relative path, bytes), manifest.toml at the root).
        SpecError, with nothing changed, for a path that breaks the naming rules or a missing
        manifest.toml."""
        problems = [p for rel, _ in files for p in path_problems(rel)]
        if FIXTURE_MANIFEST not in {rel for rel, _ in files}:
            problems.append(f"no {FIXTURE_MANIFEST} at the root of the fixture")
        if problems:
            raise SpecError(problems)
        with self.lock, self.staging() as tmp:
            root = self.path(draft_id)
            new = os.path.join(tmp, "fixture")
            for rel, data in files:
                path = os.path.join(new, *rel.split("/"))
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as fh:
                    fh.write(data)
            old = os.path.join(root, FIXTURE_DIR)
            if os.path.exists(old):
                os.replace(old, os.path.join(tmp, "old"))
            os.replace(new, old)
            self._touch(draft_id)
            return self.get(draft_id)

    def replace_discovered(self, draft_id: str, spec_text: str,
                           learned: Mapping[str, bytes]) -> Draft:
        """Replace adapter.yaml and learned/ together ({"learned/...": bytes}; empty removes
        learned/), atomically: on any failure the draft keeps both as they were. For
        build.discover, which owns learned/."""
        with self.lock, self.staging() as tmp:
            root = self.path(draft_id)
            new = os.path.join(tmp, LEARNED_DIR)
            for rel, data in learned.items():
                path = os.path.join(tmp, *rel.split("/"))
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as fh:
                    fh.write(data)
            spec_path = os.path.join(tmp, SPEC_FILE)
            with open(spec_path, "wb") as fh:
                fh.write(spec_text.encode("utf-8"))
            old, kept = os.path.join(root, LEARNED_DIR), os.path.join(tmp, "old")
            if os.path.exists(old):
                os.replace(old, kept)
            try:
                if learned:
                    os.replace(new, old)
                os.replace(spec_path, os.path.join(root, SPEC_FILE))
            except BaseException:
                if learned and os.path.exists(old):
                    shutil.rmtree(old)
                if os.path.exists(kept):
                    os.replace(kept, old)
                raise
            self._touch(draft_id)
            return self.get(draft_id)

    def delete(self, draft_id: str) -> None:
        with self.lock:
            root = self.path(draft_id)
            for path in (self._validation_path(draft_id), self._meta_path(draft_id)):
                if os.path.exists(path):
                    os.remove(path)
            shutil.rmtree(root)
            shutil.rmtree(discovery_dir(root), ignore_errors=True)

    # --- validation records --------------------------------------------------------------------

    def save_validation(self, draft_id: str, *, job_id: str, content_hash: str, ok: bool,
                        report: Mapping[str, Any]) -> None:
        """Record a finished validation (`report`: plain JSON data, kept for the caller)."""
        record = {"job_id": job_id, "content_hash": content_hash, "ok": bool(ok),
                  "finished_at": _now(), "report": dict(report)}
        with self.lock:
            self.path(draft_id)
            _write_atomic(self._validation_path(draft_id),
                          json.dumps(record, indent=1, sort_keys=True).encode("utf-8"))

    def validation(self, draft_id: str) -> dict | None:
        """The last finished validation {job_id, content_hash, ok, finished_at, report}, or
        None."""
        self.path(draft_id)
        try:
            with open(self._validation_path(draft_id), encoding="utf-8") as fh:
                return json.load(fh)
        except FileNotFoundError:
            return None

    def last_validation(self, draft_id: str) -> dict | None:
        found = self.validation(draft_id)
        return None if found is None else {k: found[k] for k in
                                           ("job_id", "content_hash", "ok", "finished_at")}


def _renamed(text: str, name: str, version: str) -> str:
    """adapter.yaml with its top-level `name:` and `version:` values replaced (a block-style
    top level, as every published definition has; anything else is left for the fast checks
    to report)."""
    for key, value in (("name", name), ("version", version)):
        text = re.sub(rf"(?m)^{key}:[ \t]*[^#\n]*?([ \t]*#.*)?$", lambda m: f"{key}: {value}"
                      + (m.group(1) or ""), text, count=1)
    return text

