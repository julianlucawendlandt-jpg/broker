"""`AdapterRepository`: the published adapter versions under ADAPTER_HOME, read-only (section 7.1).

Layout `<home>/<name>/<version>/` (utils.definition). A version directory is listed when its
name and version are well formed and it holds a DEFINITION_HASH; anything else under `home` is
skipped and reported by `problems()`. Entries starting with "." (the drafts folder, publish's
temporary directories) are not versions and are neither listed nor reported. `open` verifies the
recorded hash against the content, so a definition edited after publishing never builds.
"""
from __future__ import annotations

import datetime as dt
import os
import re
from dataclasses import dataclass

from ...contracts import UnknownAdapter
from ..utils.definition import HASH_FILE, StoredDefinition, read_definition
from ..utils.errors import DefinitionModified
from ..utils.spec import NAME, VERSION

HASH = re.compile(r"[0-9a-f]{64}\Z")


def semver(version: str) -> tuple[int, int, int]:
    """The sort key of an X.Y.Z version (1.10.0 above 1.9.0)."""
    major, minor, patch = version.split(".")
    return int(major), int(minor), int(patch)


@dataclass(frozen=True)
class StoredRef:
    name: str
    version: str
    definition_hash: str            # as recorded in DEFINITION_HASH
    published_at: str               # ISO 8601 UTC: when DEFINITION_HASH was written


class AdapterRepository:
    """The published versions under `home` (created if missing)."""

    def __init__(self, home: str):
        self.home = os.path.abspath(home)
        os.makedirs(self.home, exist_ok=True)

    def _scan(self) -> tuple[list[StoredRef], list[str]]:
        refs, problems = [], []
        for name in sorted(os.listdir(self.home)):
            folder = os.path.join(self.home, name)
            if name.startswith("."):
                continue
            if not (os.path.isdir(folder) and NAME.match(name)):
                problems.append(f"{name}: not an adapter name directory")
                continue
            for version in sorted(os.listdir(folder)):
                where = f"{name}/{version}"
                root = os.path.join(folder, version)
                if version.startswith("."):
                    continue
                if not (os.path.isdir(root) and VERSION.match(version)):
                    problems.append(f"{where}: not a version directory (X.Y.Z)")
                    continue
                ref = self._ref(name, version, root)
                if ref is None:
                    problems.append(f"{where}: no valid {HASH_FILE}")
                else:
                    refs.append(ref)
        refs.sort(key=lambda r: (r.name, semver(r.version)))
        return refs, problems

    @staticmethod
    def _ref(name: str, version: str, root: str) -> StoredRef | None:
        path = os.path.join(root, HASH_FILE)
        try:
            with open(path, "rb") as fh:
                recorded = fh.read().decode("ascii").strip()
            mtime = os.stat(path).st_mtime
        except (OSError, UnicodeDecodeError):
            return None
        if not HASH.match(recorded):
            return None
        published = dt.datetime.fromtimestamp(mtime, dt.UTC).isoformat(timespec="seconds")
        return StoredRef(name=name, version=version, definition_hash=recorded,
                         published_at=published)

    def list(self) -> list[StoredRef]:
        """Every listed version, sorted by name, then semantic version."""
        return self._scan()[0]

    def problems(self) -> list[str]:
        """Every entry under `home` that is skipped by `list` (empty if none)."""
        return self._scan()[1]

    def names(self) -> list[str]:
        """The names with at least one listed version, sorted."""
        return sorted({r.name for r in self.list()})

    def versions(self, name: str) -> list[StoredRef]:
        """The listed versions of `name`, oldest first (empty if none)."""
        return [r for r in self.list() if r.name == name]

    def ref(self, name: str, version: str | None = None) -> StoredRef:
        """The listed (name, version), or the latest version of `name` when version is None;
        UnknownAdapter naming the stored adapters (with their versions for a missing one)."""
        found = self.versions(name)
        if version is not None:
            found = [r for r in found if r.version == version]
        if not found:
            what = name if version is None else f"{name} {version}"
            known = ([f"{name} {r.version}" for r in self.versions(name)]
                     if version is not None and self.versions(name) else self.names())
            raise UnknownAdapter(what, known)
        return found[-1]

    def latest(self, name: str) -> StoredRef:
        """The highest semantic version of `name`; UnknownAdapter if none."""
        return self.ref(name)

    def open(self, name: str, version: str) -> StoredDefinition:
        """The definition of (name, version); UnknownAdapter if it is not listed, SpecError for
        a broken layout, DefinitionModified if the content no longer matches DEFINITION_HASH."""
        ref = self.ref(name, version)
        definition = read_definition(os.path.join(self.home, name, version))
        if definition.definition_hash != ref.definition_hash:
            raise DefinitionModified([f"adapter {name} {version}: definition modified after "
                                      "publish"])
        return definition
