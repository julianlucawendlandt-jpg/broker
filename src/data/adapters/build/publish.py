"""Publishing, deleting, exporting and importing stored adapter versions (section 7.1).

A published version is immutable: `publish` copies the definition into a temporary directory
inside ADAPTER_HOME, writes DEFINITION_HASH and renames it into place, so a reader sees either
nothing or the whole version. `import_zip` checks every entry before writing anything and only
ever creates a draft. The helpers (`copy_published`, `remove_published`, `zip_dir`,
`read_zip`) serve stored feature specs too (`features.build`).
"""
from __future__ import annotations

import io
import os
import secrets
import shutil
import stat
import zipfile
from collections.abc import Callable, Sequence
from typing import Any

from ..load.repository import AdapterRepository, StoredRef
from ..utils import spec as s
from ..utils.definition import (
    HASH_FILE,
    MAX_DEFINITION_MB,
    SPEC_FILE,
    TOP_LEVEL,
    path_problems,
    read_definition,
    walk,
)
from ..utils.discovered import check_definition
from ..utils.errors import AdapterExists, DraftNotValidated, SpecError
from .drafts import Draft, DraftRepository

MAX_ENTRIES = 1000


def publish(draft_dir: str, home: str, name: str, version: str, *,
            reserved: Sequence[str] = ()) -> StoredRef:
    """Publish the definition in `draft_dir` as (name, version) under `home`. SpecError if its
    layout or fast checks fail (a built-in name included, V-04; applied discovery, V-10 ..
    V-16) or adapter.yaml names another (name, version); AdapterExists if that version is
    published."""
    definition = read_definition(draft_dir)
    spec = check_definition(definition, reserved=reserved)
    if (spec.name, spec.version) != (name, version):
        raise SpecError([f"adapter.yaml declares {spec.name} {spec.version}, not {name} "
                         f"{version}"])
    repo = AdapterRepository(home)
    copy_published(definition, repo.home, name, version, AdapterExists)
    return repo.ref(name, version)


def copy_published(definition: Any, home: str, name: str, version: str,
                   exists: Callable[[str, str], Exception]) -> None:
    """Copy a definition to `<home>/<name>/<version>/` with its DEFINITION_HASH, through a
    temporary directory renamed into place; `exists(name, version)` if it is there."""
    final = os.path.join(home, name, version)
    if os.path.exists(final):
        raise exists(name, version)
    tmp = os.path.join(home, f".publish-{secrets.token_hex(8)}")
    try:
        shutil.copytree(definition.root, tmp,
                        ignore=lambda d, names: [HASH_FILE] if d == definition.root else [])
        with open(os.path.join(tmp, HASH_FILE), "w", encoding="ascii", newline="\n") as fh:
            fh.write(definition.definition_hash + "\n")
        os.makedirs(os.path.dirname(final), exist_ok=True)
        try:
            os.rename(tmp, final)           # fails if another publish got there first
        except OSError:
            if os.path.exists(final):
                raise exists(name, version) from None
            raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def publish_draft(drafts: DraftRepository, draft_id: str, home: str) -> StoredRef:
    """Publish a draft as its (name, version); DraftNotValidated unless its last validation
    passed for exactly its current content."""
    with drafts.lock:
        draft = drafts.get(draft_id)
        last = draft.last_validation
        if last is None or not last["ok"] or last["content_hash"] != draft.content_hash:
            why = ("it was never validated" if last is None else
                   "its last validation failed" if not last["ok"] else
                   "it changed after its last validation")
            raise DraftNotValidated(f"draft {draft_id} cannot be published: {why}")
        return publish(drafts.path(draft_id), home, draft.name, draft.version,
                       reserved=drafts.reserved)


def delete(home: str, name: str, version: str) -> None:
    """Remove a published version (and its name directory when it was the last); UnknownAdapter
    if it is not listed. Callers check that nothing uses it."""
    remove_published(AdapterRepository(home), name, version)


def remove_published(repo: AdapterRepository, name: str, version: str) -> None:
    """Remove a listed version from a repository (and its name directory when it was the
    last)."""
    ref = repo.ref(name, version)
    folder = os.path.join(repo.home, ref.name)
    trash = os.path.join(repo.home, f".delete-{secrets.token_hex(8)}")
    os.rename(os.path.join(folder, ref.version), trash)       # gone for readers at once
    shutil.rmtree(trash, ignore_errors=True)
    if not os.listdir(folder):
        os.rmdir(folder)


def export_zip(home: str, name: str, version: str) -> bytes:
    """A zip of the published directory (DEFINITION_HASH included), entries sorted."""
    return zip_dir(AdapterRepository(home).open(name, version).root)


def zip_dir(root: str) -> bytes:
    """A zip of every file under `root`, entries sorted."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel, path, _ in walk(root):
            if os.path.isfile(path):
                zf.write(path, rel)
    return out.getvalue()


def _entry_problems(info: zipfile.ZipInfo, top_level: Sequence[str] = TOP_LEVEL) -> list[str]:
    name = info.filename.rstrip("/") if info.is_dir() else info.filename
    problems = path_problems(name)
    if stat.S_ISLNK(info.external_attr >> 16):
        problems.append(f"{info.filename!r} is a symbolic link")
    elif not problems and name.split("/")[0] not in top_level:
        problems.append(f"{info.filename!r} is not part of a definition (allowed: "
                        f"{', '.join(top_level)})")
    return problems


def import_zip(data: bytes, drafts: DraftRepository,
               max_mb: float = MAX_DEFINITION_MB) -> Draft:
    """A new draft from an exported zip (never a published version), named by its
    adapter.yaml. SpecError, with nothing written, for a file that is not a zip, more than
    MAX_ENTRIES entries, an entry name that breaks the rules of section 3.1 (absolute, "..",
    a symbolic link, outside the layout), more than `max_mb` MB unpacked, or an adapter.yaml
    without a name and version. A DEFINITION_HASH in the zip is dropped."""
    files, name, version = read_zip(data, TOP_LEVEL, SPEC_FILE, max_mb)
    return write_draft(drafts, files, name, version)


def write_draft(drafts: DraftRepository, files: Sequence[tuple[str, bytes]], name: str,
                version: str, **meta: Any) -> Draft:
    """A new draft of the files ((relative path, bytes))."""
    with drafts.lock, drafts.staging() as tmp:
        folder = os.path.join(tmp, "draft")
        for rel, content in files:
            path = os.path.join(folder, *rel.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as fh:
                fh.write(content)
        os.makedirs(folder, exist_ok=True)
        return drafts.adopt(folder, name, version, **meta)


def read_zip(data: bytes, top_level: Sequence[str], spec_file: str,
             max_mb: float = MAX_DEFINITION_MB) -> tuple[list[tuple[str, bytes]], str, str]:
    """(files but DEFINITION_HASH, name, version) of an exported zip whose `spec_file` names
    it; SpecError for every rule `import_zip` lists."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as err:
        raise SpecError([f"not a zip file: {err}"]) from None
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ENTRIES:
            raise SpecError([f"the zip has {len(infos)} entries; the limit is {MAX_ENTRIES}"])
        problems = [p for info in infos for p in _entry_problems(info, top_level)]
        names = [i.filename for i in infos]
        problems += [f"{n!r} appears more than once" for n in sorted(set(names))
                     if names.count(n) > 1]
        total = sum(i.file_size for i in infos)
        if total > max_mb * 2 ** 20:
            problems.append(f"the zip unpacks to {total} bytes; the limit is {max_mb:g} MB")
        if spec_file not in names:
            problems.append(f"missing {spec_file}")
        if problems:
            raise SpecError(problems)
        try:        # zipfile reads no entry beyond its declared size, checked above
            files = [(i.filename, zf.read(i)) for i in infos
                     if not i.is_dir() and i.filename != HASH_FILE]
        except (zipfile.BadZipFile, OSError, EOFError) as err:
            raise SpecError([f"cannot unpack the zip: {err}"]) from None
    spec_text = dict(files)[spec_file]
    try:
        top = s.load_yaml(spec_text.decode("utf-8"))
    except (UnicodeDecodeError, SpecError):
        top = None
    name = top.get("name") if isinstance(top, dict) else None
    version = top.get("version") if isinstance(top, dict) else None
    if not (isinstance(name, str) and s.NAME.match(name)
            and isinstance(version, str) and s.VERSION.match(version)):
        raise SpecError([f"{spec_file} must declare a valid name and version to be imported"])
    return files, name, version
