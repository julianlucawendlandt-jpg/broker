"""Layer 1: independent, reproducible generators derived from (seed, keys).

Every unit that draws random numbers takes an integer seed and calls `derive(seed, *keys)` with
its own keys, so results never depend on call order or on Python's per-process hash salt.
"""
from __future__ import annotations

import hashlib
import json

import numpy as np


def stable_hash(keys: tuple) -> int:
    """64-bit BLAKE2b of the canonical encoding of `keys` (strings and ints), little-endian.

    Canonical encoding: compact JSON of the key list, UTF-8 (pinned by R-03).
    """
    text = json.dumps(list(keys), separators=(",", ":"), ensure_ascii=False)
    return int.from_bytes(hashlib.blake2b(text.encode("utf-8"), digest_size=8).digest(),
                          "little")


def derive(seed: int, *keys: str | int) -> np.random.Generator:
    """PCG64 generator from SeedSequence(seed, spawn_key=(stable_hash(keys),))."""
    return np.random.Generator(np.random.PCG64(
        np.random.SeedSequence(int(seed), spawn_key=(stable_hash(keys),))))


def derive_seed(seed: int, *keys: str | int) -> int:
    """An integer seed for a sub-unit, derived the same way (for units that take a seed)."""
    return int(derive(seed, *keys).integers(0, 2**63 - 1))
