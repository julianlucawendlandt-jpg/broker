"""Test session setup.

- Stored adapters, learned sets, discovery runs and stored feature specs come from empty
  temporary homes (ADAPTER_HOME, LEARNED_HOME, DISCOVERY_HOME, FEATURESPEC_HOME), never from
  the repository's stores (docs/ADAPTER_BUILDER_SPEC_CHANGES.md). Worker processes inherit
  the environment variables.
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
    for var, prefix in (("ADAPTER_HOME", "adapter-home-"), ("LEARNED_HOME", "learned-home-"),
                        ("DISCOVERY_HOME", "discovery-home-"),
                        ("FEATURESPEC_HOME", "featurespec-home-")):
        home = tempfile.mkdtemp(prefix=prefix)
        _HOME.append(home)
        os.environ[var] = home


def pytest_unconfigure(config):
    storage_helpers.drop()
    for home in _HOME:
        shutil.rmtree(home, ignore_errors=True)


@pytest.fixture(autouse=True)
def _empty_storage_tables():
    storage_helpers.truncate()
    yield
