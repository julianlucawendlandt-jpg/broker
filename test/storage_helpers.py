"""The test database: a fresh PostgreSQL database for the session, its tables emptied before
every test (docs/STORAGE.md).

TEST_DATABASE_URL names a server database the tests may create databases from, e.g.

    docker compose up -d postgres
    TEST_DATABASE_URL=postgresql+psycopg://postgres:postgres@127.0.0.1:5432/postgres

Without it, every test that needs the database is skipped. The session database is created on
first use, migrated with `storage.db.migrate`, and dropped at the end of the session.
"""
from __future__ import annotations

import os
import secrets

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

from storage import db

VARIABLE = "TEST_DATABASE_URL"
TABLES = ("pull", "snapshot", "source")
_state: dict = {"url": None, "engine": None}


def _admin(url: str) -> Engine:
    return create_engine(url, poolclass=NullPool, isolation_level="AUTOCOMMIT")


def database_url() -> str:
    """The URL of the session's database (created and migrated on first use); skips the test
    without TEST_DATABASE_URL."""
    if _state["url"] is None:
        server = os.environ.get(VARIABLE)
        if not server:
            pytest.skip(f"{VARIABLE} is not set (a PostgreSQL 16 server for the tests)")
        name = f"test_{os.getpid()}_{secrets.token_hex(4)}"
        admin = _admin(server)
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
        admin.dispose()
        url = make_url(server).set(database=name).render_as_string(hide_password=False)
        db.migrate(url)
        _state["url"] = url
    return _state["url"]


def engine() -> Engine:
    """A shared engine on the session database."""
    if _state["engine"] is None:
        _state["engine"] = db.connect(database_url())
    return _state["engine"]


def truncate() -> None:
    """Empty the three tables, if the session database exists."""
    if _state["url"] is None:
        return
    with engine().begin() as conn:
        conn.execute(text(f"TRUNCATE {', '.join(TABLES)} CASCADE"))


def drop() -> None:
    """Drop the session database, if it was created."""
    url = _state["url"]
    if url is None:
        return
    if _state["engine"] is not None:
        _state["engine"].dispose()
    name = make_url(url).database
    admin = _admin(os.environ[VARIABLE])
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()
    _state.update(url=None, engine=None)
