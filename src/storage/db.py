"""The database: PostgreSQL 16 or later, through SQLAlchemy Core and psycopg 3.

Three tables (the `source` before the `snapshot` that references it):

    source    a saved API connection: connector, config, encrypted secret, manifest template
    snapshot  a set of relpath -> digest with manifest.toml at the root, and its origin
    pull      one execution of a source

They are created by the Alembic revision 0001_initial (storage/migrations); `migrate(url)`
upgrades a database to the latest revision while holding MIGRATE_LOCK. Every status change is a
compare-and-set (`cas`); ids are `prefix + 16 hex` (`new_id`), retried on a primary-key clash
(`insert_new`).
"""
from __future__ import annotations

import os
import secrets
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (BigInteger, Boolean, CheckConstraint, Column, Connection, Engine,
                        ForeignKey, Index, Integer, MetaData, PrimaryKeyConstraint, Table, Text,
                        UniqueConstraint, create_engine, text, update)
from sqlalchemy.dialects.postgresql import BYTEA, JSONB, TIMESTAMP
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import NullPool

from .locks import MIGRATE_LOCK

DEFAULT_TENANT = "default"
SNAPSHOT_STATUSES = ("PENDING", "COMMITTING", "COMMITTED", "FAILED")
ORIGINS = ("UPLOAD", "PULL")
PULL_STATUSES = ("QUEUED", "RUNNING", "SUCCEEDED", "FAILED")
ACTIVE_PULL = ("QUEUED", "RUNNING")
ID_ATTEMPTS = 3
MIGRATIONS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "migrations")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


metadata = MetaData()
TS = TIMESTAMP(timezone=True)
JSON_NULLABLE = JSONB(none_as_null=True)     # Python None is SQL NULL, not JSON null

source = Table(
    "source", metadata,
    Column("id", Text, nullable=False),
    Column("tenant_id", Text, nullable=False, server_default=DEFAULT_TENANT),
    Column("name", Text, nullable=False),
    Column("connector", Text, nullable=False),
    Column("config", JSONB, nullable=False),
    Column("acquisition_hash", Text, nullable=False),
    Column("secret", BYTEA, nullable=True),
    Column("manifest_template", Text, nullable=False),
    Column("created_at", TS, nullable=False),
    Column("updated_at", TS, nullable=False),
    PrimaryKeyConstraint("id", name="source_pkey"),
    UniqueConstraint("tenant_id", "name", name="source_tenant_id_name_key"),
)

snapshot = Table(
    "snapshot", metadata,
    Column("id", Text, nullable=False),
    Column("tenant_id", Text, nullable=False, server_default=DEFAULT_TENANT),
    Column("status", Text, nullable=False),
    Column("origin", Text, nullable=False),
    Column("source_id", Text, ForeignKey("source.id", ondelete="SET NULL",
                                         name="snapshot_source_id_fkey"), nullable=True),
    Column("pull_id", Text, nullable=True),
    Column("parent_id", Text, ForeignKey("snapshot.id", ondelete="SET NULL",
                                         name="snapshot_parent_id_fkey"), nullable=True),
    Column("acquisition_hash", Text, nullable=True),
    Column("connector_state", JSON_NULLABLE, nullable=True),
    Column("origin_meta", JSONB, nullable=False),
    Column("label", Text, nullable=True),
    Column("files", JSON_NULLABLE, nullable=True),
    Column("manifest_dataset", Text, nullable=True),
    Column("manifest_adapter", Text, nullable=True),
    Column("n_files", Integer, nullable=True),
    Column("total_bytes", BigInteger, nullable=True),
    Column("error", JSON_NULLABLE, nullable=True),
    Column("created_at", TS, nullable=False),
    Column("committed_at", TS, nullable=True),
    Column("expires_at", TS, nullable=True),
    PrimaryKeyConstraint("id", name="snapshot_pkey"),
    CheckConstraint(_in("status", SNAPSHOT_STATUSES), name="snapshot_status"),
    CheckConstraint(_in("origin", ORIGINS), name="snapshot_origin"),
    CheckConstraint("(status = 'COMMITTED') = (files IS NOT NULL)", name="snapshot_files"),
    Index("snapshot_tenant_status", "tenant_id", "status"),
    Index("snapshot_source_committed", "source_id", "committed_at"),
)

pull = Table(
    "pull", metadata,
    Column("id", Text, nullable=False),
    Column("tenant_id", Text, nullable=False, server_default=DEFAULT_TENANT),
    Column("source_id", Text, ForeignKey("source.id", ondelete="CASCADE",
                                         name="pull_source_id_fkey"), nullable=False),
    Column("status", Text, nullable=False),
    Column("new_lineage", Boolean, nullable=False),
    Column("parent_snapshot_id", Text, nullable=True),
    Column("snapshot_id", Text, nullable=True),
    Column("unchanged", Boolean, nullable=True),
    Column("stats", JSON_NULLABLE, nullable=True),
    Column("error", JSON_NULLABLE, nullable=True),
    Column("created_at", TS, nullable=False),
    Column("started_at", TS, nullable=True),
    Column("finished_at", TS, nullable=True),
    PrimaryKeyConstraint("id", name="pull_pkey"),
    CheckConstraint(_in("status", PULL_STATUSES), name="pull_status"),
    Index("pull_one_active", "source_id", unique=True,
          postgresql_where=text(_in("status", ACTIVE_PULL))),
)


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id(prefix: str) -> str:
    """prefix + 16 random hex characters."""
    return prefix + secrets.token_hex(8)


def connect(url: str) -> Engine:
    """The process's engine: psycopg 3, pre-ping, a pool of 10 (+20), READ COMMITTED."""
    if not url:
        raise ValueError("no database URL")
    return create_engine(url, pool_pre_ping=True, pool_size=10, max_overflow=20,
                         isolation_level="READ COMMITTED")


def constraint(err: IntegrityError) -> str | None:
    """The name of the constraint an IntegrityError broke (psycopg's diagnostics)."""
    diag = getattr(err.orig, "diag", None)
    return getattr(diag, "constraint_name", None)


def insert_new(engine: Engine, table: Table, prefix: str, values: Mapping[str, Any],
               before: Callable[[Connection], None] | None = None) -> str:
    """Insert a row with a new id in its own transaction; the id. A clash of the primary key
    is retried up to ID_ATTEMPTS times; any other IntegrityError propagates. `before(conn)`
    runs first in the same transaction (a check under a row lock)."""
    for attempt in range(ID_ATTEMPTS):
        id = new_id(prefix)
        try:
            with engine.begin() as conn:
                if before is not None:
                    before(conn)
                conn.execute(table.insert().values(id=id, **values))
            return id
        except IntegrityError as err:
            if constraint(err) != f"{table.name}_pkey" or attempt == ID_ATTEMPTS - 1:
                raise
    raise AssertionError("unreachable")


def cas(conn: Connection, table: Table, id: str, expected: str | tuple[str, ...], new: str,
        **values: Any) -> bool:
    """UPDATE table SET status = new, values... WHERE id = id AND status IN expected; whether
    exactly one row changed."""
    allowed = (expected,) if isinstance(expected, str) else expected
    result = conn.execute(update(table).where(table.c.id == id, table.c.status.in_(allowed))
                          .values(status=new, **values))
    return result.rowcount == 1


def migrate(url: str) -> None:
    """Upgrade the database to the latest revision (`alembic upgrade head`) while holding the
    session advisory lock MIGRATE_LOCK, so concurrent starts migrate once."""
    from alembic import command
    from alembic.config import Config

    engine = create_engine(url, poolclass=NullPool)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT pg_advisory_lock(:key)"), {"key": MIGRATE_LOCK})
            conn.commit()
            try:
                config = Config()
                config.set_main_option("script_location", MIGRATIONS)
                config.attributes["connection"] = conn
                command.upgrade(config, "head")
                conn.commit()
            finally:
                conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": MIGRATE_LOCK})
                conn.commit()
    finally:
        engine.dispose()
