"""Layer 2: sources and pull jobs (docs/STORAGE.md, section 9).

A source is checked before it is stored: a known connector with a valid config, a secret when
the connector needs one, and a manifest template that names an adapter this service knows and
only files the connector writes. A pull runs in a thread of this process (connectors are
project code, not user code): the connector writes its files, the source's template becomes
manifest.toml, and the PULL snapshot is committed exactly like an upload. A pull that finds
nothing changed leaves no snapshot and points at its parent.
"""
from __future__ import annotations

import logging
import os
import posixpath
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any, BinaryIO

from data import manifest
from data.adapters import base as adapters
from data.contracts import ManifestError
from sources import base as connectors
from sources.base import Connector, PullContext
from sources.http import Budget, HttpClient
from storage.errors import TooLarge
from storage.paths import MANIFEST, DataRoot, remove_tree
from storage.pulls import PullStore, Source, SourceStore
from storage.snapshots import Snapshot, SnapshotStore

from . import convert
from . import models as m
from .config import ServiceConfig
from .errors import RequestInvalid
from .registry import EventLog, Registry
from .secrets import SecretBox
from .snapshots import DATA_ROOT_LABEL, Snapshots, hide

log = logging.getLogger(__name__)
TEMPLATE_FIELDS = ("name", "connector", "config", "manifest_template")


class ParentBlobs:
    """The files of a committed parent snapshot, as the connector sees them (ParentFiles)."""

    def __init__(self, store: SnapshotStore, snap: Snapshot):
        self._store, self._snap = store, snap

    def relpaths(self) -> list[str]:
        return sorted(self._snap.files or {})

    def open(self, relpath: str) -> BinaryIO:
        entry = (self._snap.files or {})[relpath]
        return self._store.blobs.open(self._snap.tenant_id, str(entry["digest"]))


def _files(folder: str) -> list[str]:
    """The relpaths of every file under folder, sorted."""
    found = []
    for dirpath, _, names in os.walk(folder):
        found += [os.path.relpath(os.path.join(dirpath, n), folder).replace(os.sep, "/")
                  for n in names]
    return sorted(found)


def template_problems(connector: Connector, config: Mapping[str, Any],
                      template: str) -> list[str]:
    """Every problem of a source's manifest template: it must parse, name a known adapter and
    name only files the connector writes."""
    try:
        raw = manifest.parse(template)
    except ManifestError as err:
        return [f"manifest_template: {p}" for p in err.problems]
    problems = []
    dataset = raw.get("dataset")
    adapter = dataset.get("adapter") if isinstance(dataset, Mapping) else None
    known = adapters.known()
    if not adapter:
        problems.append("manifest_template: no [dataset] adapter")
    elif adapter not in known:
        problems.append(f"manifest_template: [dataset] adapter {adapter!r} is not one of "
                        f"{', '.join(known)}")
    outputs = set(connector.outputs(config))
    for path in manifest.file_paths(raw):
        if posixpath.normpath(path) not in outputs:
            problems.append(f"manifest_template: names {path!r}, which the connector does not "
                            f"write (it writes {', '.join(sorted(outputs))})")
    return problems


class Pulls:
    """Sources (create, change, delete) and pulls (start, run, read)."""

    def __init__(self, config: ServiceConfig, registry: Registry, root: DataRoot,
                 snapshots: Snapshots, sources: SourceStore, pulls: PullStore, box: SecretBox):
        self.config, self.registry, self.root = config, registry, root
        self.snapshots, self.sources, self.pulls, self.box = snapshots, sources, pulls, box
        self._executor = ThreadPoolExecutor(config.max_concurrent_pulls,
                                            thread_name_prefix="pull")

    def shutdown(self) -> None:
        """Cancel queued pulls; a running pull cannot be stopped and is recovered at the next
        start."""
        self._executor.shutdown(wait=False, cancel_futures=True)

    # --- Sources -------------------------------------------------------------------------------

    def _checked(self, values: Mapping[str, Any], has_secret: bool) -> dict[str, Any]:
        """The source columns of `values` (name, connector, config, manifest_template), the
        template defaulted and the acquisition_hash computed; RequestInvalid listing every
        problem."""
        try:
            connector = connectors.get(values["connector"])
        except KeyError as err:
            raise RequestInvalid("the source is invalid", [f"connector: {err.args[0]}"]) \
                from None
        config = dict(values["config"])
        problems = [f"config: {p}" for p in connector.check_config(config)]
        template = values.get("manifest_template")
        if not problems:
            if connector.needs_secret(config) and not has_secret:
                problems.append(f"secret: the {connector.kind} connector needs a secret for "
                                "this config")
            if template is None:
                template = connector.default_template(config, values["name"])
                if template is None:
                    problems.append(f"manifest_template: required, the {connector.kind} "
                                    "connector has no default for this config")
            if template is not None:
                problems += template_problems(connector, config, template)
        if problems:
            raise RequestInvalid("the source is invalid", problems)
        return {"name": values["name"], "connector": connector.kind, "config": config,
                "manifest_template": template,
                "acquisition_hash": connectors.acquisition_hash(connector, config)}

    def create_source(self, body: m.CreateSource) -> m.Source:
        given = body.model_dump(exclude_unset=True)
        values = self._checked(given, has_secret="secret" in given)
        secret = self.box.encrypt(given["secret"]) if "secret" in given else None
        return convert.source(self.sources.create(**values, secret=secret))

    def update_source(self, id: str, body: m.PatchSource) -> m.Source:
        """Change the given fields and recompute the acquisition_hash; the stored template is
        kept unless one is given, and must still fit the connector and config. PullActive while
        a pull is QUEUED or RUNNING."""
        given = body.model_dump(exclude_unset=True)
        secret_given = "secret" in given
        secret = given.pop("secret", None)
        token = None if secret is None else self.box.encrypt(secret)

        def change(current: Source) -> dict[str, Any]:
            values = {f: getattr(current, f) for f in TEMPLATE_FIELDS} | given
            has_secret = token is not None if secret_given else current.has_secret
            columns = self._checked(values, has_secret)
            if secret_given:
                columns["secret"] = token
            return columns

        return convert.source(self.sources.update(id, change))

    def get_source(self, id: str) -> m.Source:
        return convert.source(self.sources.get(id))

    def list_sources(self) -> list[m.Source]:
        return [convert.source(s) for s in self.sources.list()]

    def delete_source(self, id: str) -> None:
        self.sources.delete(id)

    # --- Pulls ---------------------------------------------------------------------------------

    def start(self, source_id: str, new_lineage: bool) -> m.Pull:
        """Queue a pull (PULL_ACTIVE, LINEAGE_CHANGED); its job runs in the pull pool."""
        pull = self.pulls.start(source_id, new_lineage,
                                merges=lambda s: connectors.get(s.connector).merges(s.config))
        events = self.registry.open_pull_log(pull.id)
        events.append("pull.status", {"status": "QUEUED"})
        try:
            self._executor.submit(self._run, pull.id, events)
        except RuntimeError as exc:                     # shutting down
            self._finish_failed(pull.id, None, events, exc)
        return convert.pull(self.pulls.get(pull.id))

    def get_pull(self, id: str) -> m.Pull:
        return convert.pull(self.pulls.get(id))

    def list_pulls(self, source_id: str) -> list[m.Pull]:
        """Newest first; NotFound for an unknown source."""
        self.sources.get(source_id)
        return [convert.pull(p) for p in self.pulls.list(source_id)]

    def pull_events(self, id: str) -> EventLog:
        """The pull's event log; for a pull of an earlier process, a closed log holding only
        its current status."""
        found = self.registry.pull_log(id)
        if found is not None:
            return found
        pull = self.pulls.get(id)
        events = EventLog()
        events.append("pull.status", {"status": pull.status})
        events.close()
        return events

    def _run(self, pull_id: str, events: EventLog) -> None:
        """The pull job (docs/STORAGE.md, section 9.3, job steps 1 to 8)."""
        if not self.pulls.running(pull_id):
            events.close()
            return
        events.append("pull.status", {"status": "RUNNING"})
        out_dir = os.path.join(self.root.tmp, f"pull-{pull_id}")
        snap_id = None
        try:
            pull = self.pulls.get(pull_id)
            source = self.sources.get(pull.source_id)
            connector = connectors.get(source.connector)
            snap = self.snapshots.store.create(
                origin="PULL", source_id=source.id, pull_id=pull_id,
                parent_id=pull.parent_snapshot_id, acquisition_hash=source.acquisition_hash,
                origin_meta={"connector": connector.kind, "connector_version": connector.version})
            snap_id = snap.id
            secret = None if source.secret is None else self.box.decrypt(source.secret)
            parent = (None if pull.parent_snapshot_id is None
                      else self.snapshots.store.committed(pull.parent_snapshot_id))
            deadline = time.monotonic() + self.config.pull_wall_seconds
            os.makedirs(out_dir)

            def progress(message: str, counts: Mapping[str, int]) -> None:
                events.append("pull.progress", m.EventPullProgress(
                    message=message, counts=dict(counts)).model_dump())

            def deadline_passed() -> bool:
                return time.monotonic() > deadline

            with HttpClient(timeout=self.config.http_timeout_seconds,
                            max_response_bytes=self.config.http_max_response_bytes,
                            budget=Budget(self.config.pull_max_bytes),
                            allow_private_hosts=self.config.allow_private_hosts,
                            allow_insecure_http=self.config.allow_insecure_http,
                            deadline_passed=deadline_passed) as http:
                result = connector.pull(PullContext(
                    pull_id=pull_id, config=source.config, secret=secret, http=http,
                    out_dir=out_dir,
                    parent=None if parent is None else ParentBlobs(self.snapshots.store, parent),
                    state={} if parent is None else dict(parent.connector_state or {}),
                    progress=progress, deadline_passed=deadline_passed))
            written = _files(out_dir)
            if MANIFEST in written:
                raise RuntimeError(f"the {connector.kind} connector wrote {MANIFEST}; the "
                                   "source's template is the manifest")
            for rel in written:
                path = os.path.join(out_dir, *rel.split("/"))
                if os.path.getsize(path) > self.config.max_file_bytes:
                    raise TooLarge(self.config.max_file_bytes, f"the pulled file {rel!r}")
                self.snapshots.stage(snap_id, rel, path, origin="PULL")
            self.snapshots.stage_stream(snap_id, MANIFEST,
                                        [source.manifest_template.encode("utf-8")],
                                        origin="PULL")
            carried = {rel: (parent.files or {})[rel] for rel in result.carried} \
                if parent is not None else {}
            committed = self.snapshots.store.commit(
                snap_id, self.snapshots.check(snap_id), carried=carried,
                connector_state=result.state, unchanged_vs=pull.parent_snapshot_id)
            self.pulls.finish(pull_id, "SUCCEEDED", snapshot_id=committed.snapshot.id,
                              unchanged=committed.unchanged, stats=dict(result.stats))
            events.append("pull.status", {"status": "SUCCEEDED"})
            events.close()
        except Exception as exc:                # noqa: BLE001 - every failure ends the pull
            self._finish_failed(pull_id, snap_id, events, exc)
        finally:
            remove_tree(out_dir)

    def _finish_failed(self, pull_id: str, snap_id: str | None, events: EventLog,
                       exc: Exception) -> None:
        """The pull FAILED with the Problem of exc, its snapshot FAILED (staging removed)."""
        problem = hide(convert.problem(exc), self.root.path, DATA_ROOT_LABEL)
        if problem.code == "INTERNAL":
            log.error("pull %s failed", pull_id, exc_info=exc)
        error = problem.model_dump()
        try:
            if snap_id is not None:
                self.snapshots.store.fail(snap_id, ("PENDING", "COMMITTING"), error)
            self.pulls.finish(pull_id, "FAILED", error=error)
        except Exception:                       # noqa: BLE001 - recovered at the next start
            log.exception("could not record the failure of pull %s", pull_id)
        events.append("pull.error", m.EventPullError(**problem.model_dump()).model_dump())
        events.append("pull.status", {"status": "FAILED"})
        events.close()

