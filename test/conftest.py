"""Test session setup.

- Stored adapters come from an empty temporary ADAPTER_HOME, never from the repository's
  adapter_store/ (docs/ADAPTER_BUILDER_SPEC_CHANGES.md). Worker processes inherit the
  environment variable.
- The storage tables of the session's test database are emptied before every test
  (storage_helpers; the database exists only once a test asked for it).
"""
from __future__ import annotations

import os
import shutil
import tempfile

import pytest

import storage_helpers

_HOME: list[str] = []


def pytest_configure(config):
    home = tempfile.mkdtemp(prefix="adapter-home-")
    _HOME.append(home)
    os.environ["ADAPTER_HOME"] = home


def pytest_unconfigure(config):
    storage_helpers.drop()
    for home in _HOME:
        shutil.rmtree(home, ignore_errors=True)


@pytest.fixture(autouse=True)
def _empty_storage_tables():
    storage_helpers.truncate()
    yield
