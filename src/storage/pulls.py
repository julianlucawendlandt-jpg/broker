"""The source and pull rows.

A source is a saved API connection; a pull is one execution of it and produces at most one
snapshot. At most one pull per source is QUEUED or RUNNING: the partial unique index
`pull_one_active` makes that hold under concurrent requests. Changing or deleting a source and
starting a pull lock the source row, so they are serialised.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, delete, exists, select, update
from sqlalchemy.exc import IntegrityError

from . import db
from .errors import LineageChanged, NameTaken, NotFound, PullActive

S, P = db.source, db.pull


@dataclass(frozen=True)
class Source:
    id: str
    tenant_id: str
    name: str
    connector: str
    config: Mapping[str, Any]
    acquisition_hash: str
    secret: bytes | None              # the Fernet token; never leaves the service
    manifest_template: str
    created_at: datetime
    updated_at: datetime

    @property
    def has_secret(self) -> bool:
        return self.secret is not None


@dataclass(frozen=True)
class Pull:
    id: str
    tenant_id: str
    source_id: str
    status: str
    new_lineage: bool
    parent_snapshot_id: str | None
    snapshot_id: str | None
    unchanged: bool | None
    stats: Mapping[str, int] | None
    error: Mapping[str, Any] | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


def _source(row: Any) -> Source:
    values = dict(row._mapping)
    if values["secret"] is not None:
        values["secret"] = bytes(values["secret"])
    return Source(**values)


def _active(conn: Any, source_id: str) -> bool:
    return bool(conn.execute(select(exists().where(
        P.c.source_id == source_id, P.c.status.in_(db.ACTIVE_PULL)))).scalar())


class SourceStore:
    def __init__(self, engine: Engine, tenant: str = db.DEFAULT_TENANT):
        self.engine, self.tenant = engine, tenant

    def _locked(self, conn: Any, id: str) -> Source:
        row = conn.execute(select(S).where(S.c.id == id, S.c.tenant_id == self.tenant)
                           .with_for_update()).first()
        if row is None:
            raise NotFound("source", id)
        return _source(row)

    def create(self, *, name: str, connector: str, config: Mapping[str, Any],
               acquisition_hash: str, secret: bytes | None, manifest_template: str) -> Source:
        """A new source; NameTaken if the tenant has a source of that name."""
        now = db.utcnow()
        try:
            id = db.insert_new(self.engine, S, "src_", {
                "tenant_id": self.tenant, "name": name, "connector": connector,
                "config": dict(config), "acquisition_hash": acquisition_hash, "secret": secret,
                "manifest_template": manifest_template, "created_at": now, "updated_at": now})
        except IntegrityError as err:
            if db.constraint(err) == "source_tenant_id_name_key":
                raise NameTaken(name) from None
            raise
        return self.get(id)

    def get(self, id: str) -> Source:
        with self.engine.connect() as conn:
            row = conn.execute(select(S).where(S.c.id == id, S.c.tenant_id == self.tenant)).first()
        if row is None:
            raise NotFound("source", id)
        return _source(row)

    def list(self) -> list[Source]:
        """By name."""
        with self.engine.connect() as conn:
            rows = conn.execute(select(S).where(S.c.tenant_id == self.tenant)
                                .order_by(S.c.name)).all()
        return [_source(r) for r in rows]

    def update(self, id: str, change: Callable[[Source], Mapping[str, Any]]) -> Source:
        """Update a source with the columns `change(current)` returns, under the row lock
        (`change` may raise to refuse). PullActive while a pull is QUEUED or RUNNING;
        NameTaken for a name in use."""
        values: dict[str, Any] = {}
        try:
            with self.engine.begin() as conn:
                current = self._locked(conn, id)
                if _active(conn, id):
                    raise PullActive(id)
                values = dict(change(current))
                if values:
                    conn.execute(update(S).where(S.c.id == id)
                                 .values(**values, updated_at=db.utcnow()))
        except IntegrityError as err:
            if db.constraint(err) == "source_tenant_id_name_key":
                raise NameTaken(str(values.get("name"))) from None
            raise
        return self.get(id)

    def delete(self, id: str) -> None:
        """Delete a source and its pulls; its snapshots stay, without a source. PullActive while
        a pull is QUEUED or RUNNING."""
        with self.engine.begin() as conn:
            self._locked(conn, id)
            if _active(conn, id):
                raise PullActive(id)
            conn.execute(delete(S).where(S.c.id == id))


class PullStore:
    def __init__(self, engine: Engine, tenant: str = db.DEFAULT_TENANT):
        self.engine, self.tenant = engine, tenant

    def start(self, source_id: str, new_lineage: bool,
              merges: Callable[[Source], bool]) -> Pull:
        """Queue a pull of a source (docs/STORAGE.md, section 9.3).

        The candidate parent is the source's latest COMMITTED snapshot. For a merging source
        (`merges(source)`), a candidate with another acquisition_hash raises LineageChanged
        unless `new_lineage`; with `new_lineage` there is no parent. For any other source the
        candidate is the parent only when the hashes match. The candidates are share-locked, so
        a concurrent deletion of one either waits for this pull or is skipped by it.
        PullActive if the source has a QUEUED or RUNNING pull."""
        with self.engine.begin() as conn:
            row = conn.execute(select(S).where(S.c.id == source_id, S.c.tenant_id == self.tenant)
                               .with_for_update()).first()
            if row is None:
                raise NotFound("source", source_id)
            src = _source(row)
            T = db.snapshot
            candidates = conn.execute(
                select(T.c.id, T.c.acquisition_hash)
                .where(T.c.source_id == source_id, T.c.status == "COMMITTED")
                .order_by(T.c.committed_at.desc(), T.c.id.desc())
                .with_for_update(read=True)).all()
            parent = None
            if candidates and not new_lineage:
                same = candidates[0].acquisition_hash == src.acquisition_hash
                if not same and merges(src):
                    raise LineageChanged(source_id)
                parent = candidates[0].id if same else None
            for attempt in range(db.ID_ATTEMPTS):
                id = db.new_id("pull_")
                try:
                    with conn.begin_nested():
                        conn.execute(P.insert().values(
                            id=id, tenant_id=self.tenant, source_id=source_id, status="QUEUED",
                            new_lineage=new_lineage, parent_snapshot_id=parent,
                            created_at=db.utcnow()))
                    break
                except IntegrityError as err:
                    if db.constraint(err) == "pull_one_active":
                        raise PullActive(source_id) from None
                    if db.constraint(err) != "pull_pkey" or attempt == db.ID_ATTEMPTS - 1:
                        raise
        return self.get(id)

    def get(self, id: str) -> Pull:
        with self.engine.connect() as conn:
            row = conn.execute(select(P).where(P.c.id == id, P.c.tenant_id == self.tenant)).first()
        if row is None:
            raise NotFound("pull", id)
        return Pull(**row._mapping)

    def list(self, source_id: str) -> list[Pull]:
        """The source's pulls, newest first."""
        with self.engine.connect() as conn:
            rows = conn.execute(select(P).where(P.c.source_id == source_id,
                                                P.c.tenant_id == self.tenant)
                                .order_by(P.c.created_at.desc(), P.c.id.desc())).all()
        return [Pull(**r._mapping) for r in rows]

    def running(self, id: str) -> bool:
        """CAS QUEUED -> RUNNING, setting started_at; whether it changed."""
        with self.engine.begin() as conn:
            return db.cas(conn, P, id, "QUEUED", "RUNNING", started_at=db.utcnow())

    def finish(self, id: str, status: str, *, snapshot_id: str | None = None,
               unchanged: bool | None = None, stats: Mapping[str, int] | None = None,
               error: Mapping[str, Any] | None = None) -> bool:
        """CAS RUNNING (or QUEUED, for a pull that never started) -> SUCCEEDED or FAILED;
        whether it changed."""
        if status not in ("SUCCEEDED", "FAILED"):
            raise ValueError(f"a pull finishes SUCCEEDED or FAILED, not {status!r}")
        with self.engine.begin() as conn:
            return db.cas(conn, P, id, db.ACTIVE_PULL, status, snapshot_id=snapshot_id,
                          unchanged=unchanged, stats=None if stats is None else dict(stats),
                          error=None if error is None else dict(error),
                          finished_at=db.utcnow())

    def recover(self, error: Mapping[str, Any]) -> int:
        """At start: every QUEUED or RUNNING pull -> FAILED with `error`; how many."""
        with self.engine.begin() as conn:
            return conn.execute(update(P).where(P.c.status.in_(db.ACTIVE_PULL))
                                .values(status="FAILED", error=dict(error),
                                        finished_at=db.utcnow())).rowcount
