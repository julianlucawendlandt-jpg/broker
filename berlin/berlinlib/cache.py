"""Layer 1: fetch open data once and keep it on disk.

Every byte a use case reads comes from here, so a run is reproducible and a second run costs no
traffic. The cache records for every file the URL it came from, its SHA-256 and when it was
fetched; `manifest()` is the provenance a submission has to show.

The cache directory holds downloaded data only -- never code, never anything this project
executes. Files in it are untrusted input: readers in `tables` and `geo` parse them as data.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import SourceUnavailable

MANIFEST = "_manifest.json"
USER_AGENT = "recoverability-berlin-open-data/1.0 (+open data competition entry)"
TIMEOUT = 180.0

#: The first bytes of an HTML page; a catalogued CSV link that answers with one is broken.
_HTML_MARKERS = (b"<!doctype html", b"<html", b"<!DOCTYPE HTML")

#: What a format's bytes must start with, for the formats the use cases download.
_MAGIC: Mapping[str, tuple[bytes, ...]] = {
    "zip": (b"PK\x03\x04",),
    "gz": (b"\x1f\x8b",),
    "xlsx": (b"PK\x03\x04",),
}


@dataclass(frozen=True)
class CachedFile:
    """One file in the cache, with the provenance of its download."""
    name: str
    path: Path
    url: str
    sha256: str
    bytes: int
    fetched_at: str
    content_type: str | None = None
    manual: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "url": self.url, "sha256": self.sha256, "bytes": self.bytes,
                "fetched_at": self.fetched_at, "content_type": self.content_type,
                "manual": self.manual}


def _now() -> str:
    return dt.datetime.now(dt.UTC).replace(microsecond=0).isoformat()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def looks_like_html(head: bytes) -> bool:
    """Whether `head` starts an HTML document (after optional whitespace or a BOM)."""
    stripped = head.lstrip(b"\xef\xbb\xbf \t\r\n")[:64].lower()
    return any(stripped.startswith(m.lower()) for m in _HTML_MARKERS)


class Cache:
    """Downloaded open data under one directory, with a provenance manifest.

    `root` is created on first use. A file is downloaded once; later calls return the cached
    path unless `refresh` is given. A file the user placed in the directory by hand is used as
    it is and recorded as `manual`, which is how the use cases work around catalogued links
    that no longer serve their declared format.
    """

    def __init__(self, root: str | os.PathLike[str]):
        self.root = Path(root)
        self._entries: dict[str, dict[str, Any]] | None = None

    # --- the manifest ---------------------------------------------------------------------

    @property
    def manifest_path(self) -> Path:
        return self.root / MANIFEST

    def _load(self) -> dict[str, dict[str, Any]]:
        if self._entries is None:
            try:
                raw = json.loads(self.manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raw = {}
            self._entries = {k: v for k, v in raw.items() if isinstance(v, dict)}
        return self._entries

    def _save(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        text = json.dumps(self._load(), indent=2, sort_keys=True, ensure_ascii=False)
        self.manifest_path.write_text(text + "\n", encoding="utf-8")

    def manifest(self) -> list[CachedFile]:
        """Every file in the cache, sorted by name: the provenance of a run."""
        return [self._entry(name) for name in sorted(self._load())
                if (self.root / name).exists()]

    def _entry(self, name: str) -> CachedFile:
        rec = self._load().get(name, {})
        return CachedFile(name=name, path=self.root / name, url=str(rec.get("url", "")),
                          sha256=str(rec.get("sha256", "")), bytes=int(rec.get("bytes", 0)),
                          fetched_at=str(rec.get("fetched_at", "")),
                          content_type=rec.get("content_type"),
                          manual=bool(rec.get("manual", False)))

    # --- getting files --------------------------------------------------------------------

    def local(self, name: str) -> Path | None:
        """The cached path of `name`, or None if it is not there."""
        path = self.root / name
        return path if path.exists() and path.stat().st_size > 0 else None

    def adopt(self, name: str, url: str = "") -> CachedFile:
        """Record a file the user placed in the cache by hand (so it appears in the manifest).
        Raises SourceUnavailable if it is not there."""
        path = self.local(name)
        if path is None:
            raise SourceUnavailable(url or name, f"no file {name!r} in {self.root}",
                                    "download it by hand and save it under that name",
                                    expected_name=name)
        self._load()[name] = {"url": url, "sha256": _sha256(path), "bytes": path.stat().st_size,
                              "fetched_at": _now(), "content_type": None, "manual": True}
        self._save()
        return self._entry(name)

    def fetch(self, url: str, name: str, *, expect: str = "any", refresh: bool = False,
              remedy: str | None = None) -> Path:
        """The cached path of `url`, downloading it as `name` if needed.

        `expect` is the format the source declares ("csv", "json", "zip", "gz", "xlsx" or
        "any"); a response that is an HTML page instead, or whose first bytes are not the
        format's, raises SourceUnavailable rather than being cached. `remedy` is shown to the
        user in that case, next to the default advice to download the file by hand.
        """
        cached = self.local(name)
        if cached is not None and not refresh:
            if name not in self._load():
                self.adopt(name, url)
            return cached
        self.root.mkdir(parents=True, exist_ok=True)
        part = self.root / (name + ".part")
        part.parent.mkdir(parents=True, exist_ok=True)
        content_type = self._download(url, part, name, expect, remedy)
        target = self.root / name
        part.replace(target)
        self._load()[name] = {"url": url, "sha256": _sha256(target),
                              "bytes": target.stat().st_size, "fetched_at": _now(),
                              "content_type": content_type, "manual": False}
        self._save()
        return target

    def _download(self, url: str, part: Path, name: str, expect: str,
                  remedy: str | None) -> str | None:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                                       "Accept": "*/*"})
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                content_type = response.headers.get("Content-Type")
                head = response.read(4096)
                self._check(url, name, head, expect, content_type, remedy)
                with part.open("wb") as fh:
                    fh.write(head)
                    while chunk := response.read(1 << 20):
                        fh.write(chunk)
        except urllib.error.HTTPError as err:
            part.unlink(missing_ok=True)
            raise SourceUnavailable(url, f"HTTP {err.code} {err.reason}",
                                    remedy or self._default_remedy(name),
                                    expected_name=name) from err
        except (urllib.error.URLError, TimeoutError, OSError) as err:
            part.unlink(missing_ok=True)
            raise SourceUnavailable(url, f"not reachable ({err})",
                                    remedy or self._default_remedy(name),
                                    expected_name=name) from err
        except SourceUnavailable:
            part.unlink(missing_ok=True)
            raise
        return content_type

    def _check(self, url: str, name: str, head: bytes, expect: str, content_type: str | None,
               remedy: str | None) -> None:
        if expect == "any":
            return
        if looks_like_html(head):
            raise SourceUnavailable(
                url, f"the link declares {expect.upper()} but serves an HTML page "
                     f"(Content-Type: {content_type})",
                remedy or self._default_remedy(name), expected_name=name)
        magic = _MAGIC.get(expect)
        if magic and not any(head.startswith(m) for m in magic):
            raise SourceUnavailable(url, f"the response does not begin like a {expect} file",
                                    remedy or self._default_remedy(name), expected_name=name)

    def _default_remedy(self, name: str) -> str:
        return (f"download the file by hand and save it as {self.root / name}; "
                "the use case then reads it from there")
