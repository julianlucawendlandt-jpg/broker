"""Shared fixtures of the Berlin use case tests.

The offline suite never touches the network: everything it needs is either computed (the sun,
the calendar) or written into a temporary directory by a fixture. Tests that do download are
marked `network` and deselected by default.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from berlinlib.cache import Cache

#: The cache a `network` test uses, so a developer's downloads are reused between runs.
SHARED_CACHE = Path(__file__).resolve().parent.parent / "cache"


@pytest.fixture
def cache(tmp_path: Path) -> Cache:
    """An empty cache under the test's temporary directory."""
    return Cache(tmp_path / "cache")


@pytest.fixture(scope="session")
def live_cache() -> Cache:
    """The repository's download cache, for tests marked `network`."""
    return Cache(SHARED_CACHE)
