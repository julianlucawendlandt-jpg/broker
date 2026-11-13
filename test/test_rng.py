"""Layer 1: core.rng (R-01 to R-03)."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import numpy as np

from core import rng

# R-03 reference value. The spec fixes BLAKE2b over "a canonical encoding" without defining
# the encoding; this value pins the choice made here (see docs/SPEC_CHANGES.md):
#   blake2b(json.dumps(list(keys), separators=(",", ":"), ensure_ascii=False).encode("utf-8"),
#           digest_size=8) read as a little-endian unsigned integer.
STABLE_HASH_A1 = 6122212360037925922


def test_r01_same_keys_give_identical_draws():
    a = rng.derive(0, "a").random(10)
    b = rng.derive(0, "a").random(10)
    np.testing.assert_array_equal(a, b)


def test_r02_different_keys_give_different_draws():
    assert rng.derive(0, "a").random() != rng.derive(0, "b").random()


def test_r03_stable_hash_is_fixed_across_processes():
    assert rng.stable_hash(("a", 1)) == STABLE_HASH_A1
    src = Path(__file__).resolve().parents[1] / "src"
    code = "from core import rng; print(rng.stable_hash(('a', 1)))"
    for hash_seed in ("0", "12345"):
        env = {**os.environ, "PYTHONHASHSEED": hash_seed, "PYTHONPATH": str(src)}
        out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True,
                             text=True, check=True)
        assert int(out.stdout.strip()) == STABLE_HASH_A1
