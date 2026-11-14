"""Test session setup: stored adapters come from an empty temporary ADAPTER_HOME, never from the
repository's adapter_store/ (docs/ADAPTER_BUILDER_SPEC_CHANGES.md). Worker processes inherit the
environment variable."""
from __future__ import annotations

import os
import shutil
import tempfile

_HOME: list[str] = []


def pytest_configure(config):
    home = tempfile.mkdtemp(prefix="adapter-home-")
    _HOME.append(home)
    os.environ["ADAPTER_HOME"] = home


def pytest_unconfigure(config):
    for home in _HOME:
        shutil.rmtree(home, ignore_errors=True)
