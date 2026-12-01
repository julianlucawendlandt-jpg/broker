"""The connector protocol, the context and result of a pull, and the registry of connectors.

    kind, version             "rest" or "n8n"; `version` changes whenever the output bytes for
                              the same input change
    check_config(config)      every problem of a config (empty if none)
    needs_secret(config)      whether a pull needs the source's secret
    merges(config)            whether a pull extends its parent snapshot (a change of the
                              acquisition fields then needs a new lineage)
    outputs(config)           the relpaths a manifest template may name (always written)
    acquisition_fields(config)  everything that changes what is fetched or kept, not what is
                              derived from it
    default_template(config, name)  manifest.toml for a source without one, or None
    pull(ctx)                 write the files into ctx.out_dir; the PullResult

`acquisition_hash` = SHA-256 hex of canonical_json({"connector": kind, "version": version,
"fields": acquisition_fields(config)}).
"""
from __future__ import annotations

import functools
import hashlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, BinaryIO, Protocol

from .http import HttpClient
from .records import canonical_json


class ParentFiles(Protocol):
    """The files of a pull's parent snapshot, read-only; a connector never sees a path of the
    store."""

    def relpaths(self) -> list[str]: ...

    def open(self, relpath: str) -> BinaryIO: ...


@dataclass
class PullContext:
    pull_id: str
    config: Mapping[str, Any]
    secret: str | None
    http: HttpClient
    out_dir: str                         # empty; the connector writes its files here
    parent: ParentFiles | None
    state: Mapping[str, Any]             # the parent's connector_state, {} without a parent
    progress: Callable[[str, Mapping[str, int]], None]
    deadline_passed: Callable[[], bool]  # HttpClient checks it before every request


@dataclass
class PullResult:
    state: Mapping[str, Any]             # JSON; becomes the snapshot's connector_state
    stats: Mapping[str, int]
    carried: tuple[str, ...] = ()        # parent relpaths reused as they are


class Connector(Protocol):
    kind: str
    version: str

    def check_config(self, config: Mapping[str, Any]) -> list[str]: ...

    def needs_secret(self, config: Mapping[str, Any]) -> bool: ...

    def merges(self, config: Mapping[str, Any]) -> bool: ...

    def outputs(self, config: Mapping[str, Any]) -> tuple[str, ...]: ...

    def acquisition_fields(self, config: Mapping[str, Any]) -> Mapping[str, Any]: ...

    def default_template(self, config: Mapping[str, Any], name: str) -> str | None: ...

    def pull(self, ctx: PullContext) -> PullResult: ...


def acquisition_hash(connector: Connector, config: Mapping[str, Any]) -> str:
    text = canonical_json({"connector": connector.kind, "version": connector.version,
                           "fields": connector.acquisition_fields(config)})
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@functools.cache
def connectors() -> dict[str, Connector]:
    """The connectors by kind."""
    from .n8n import N8nConnector
    from .rest import RestConnector
    return {c.kind: c for c in (RestConnector(), N8nConnector())}


def get(kind: str) -> Connector:
    """The connector of `kind`; KeyError naming the known kinds."""
    found = connectors().get(kind)
    if found is None:
        raise KeyError(f"no connector {kind!r}; connectors: {', '.join(sorted(connectors()))}")
    return found
