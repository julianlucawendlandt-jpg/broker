"""The host builtins of Starlark logic, spec_version 1 (the complete list: BUILTINS and
CONSTANTS).

Pure Python functions: none reads a clock, a file, the environment or global randomness. Each
checks the types and sizes of its arguments (strings up to MAX_STRING characters, lists up to
MAX_LIST elements) and raises StarlarkError(kind=RUNTIME) otherwise. Adding a builtin is a
framework release.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from core import rng

from ... import featurekit
from .errors import StarlarkError

MAX_STRING = 100_000
MAX_LIST = 1_000_000
COMPLEMENT = str.maketrans("ACGTNacgtn", "TGCANtgcan")


def _fail(name: str, message: str) -> StarlarkError:
    return StarlarkError("RUNTIME", f"{name}: {message}")


def _string(name: str, value: Any, arg: str = "s") -> str:
    if not isinstance(value, str):
        raise _fail(name, f"{arg} must be a string, not {type(value).__name__}")
    if len(value) > MAX_STRING:
        raise _fail(name, f"{arg} has {len(value)} characters; the limit is {MAX_STRING}")
    return value


def _count(name: str, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _fail(name, f"n must be an integer, not {type(value).__name__}")
    if not 0 <= value <= MAX_LIST:
        raise _fail(name, f"n = {value} is outside 0 .. {MAX_LIST}")
    return value


def _real(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _fail(name, f"x must be a number, not {type(value).__name__}")
    return float(value)


def encode(s: Any) -> list[int]:
    """A/C/G/T (U read as T) -> 0/1/2/3, anything else -> -1, as featurekit.encode."""
    return featurekit.encode(_string("encode", s).replace("U", "T")).tolist()


def revcomp(s: Any) -> str:
    """The reverse complement over A, C, G, T, N (either case); RUNTIME for any other letter."""
    s = _string("revcomp", s)
    bad = sorted(set(s) - set("ACGTNacgtn"))
    if bad:
        raise _fail("revcomp", f"letters outside A, C, G, T, N: {''.join(bad)!r}")
    return s.translate(COMPLEMENT)[::-1]


def find_all(s: Any, motif: Any) -> list[int]:
    """The start of every occurrence of `motif` in `s`, overlapping ones included."""
    s, motif = _string("find_all", s), _string("find_all", motif, "motif")
    if not motif:
        raise _fail("find_all", "motif is empty")
    out, start = [], s.find(motif)
    while start >= 0:
        out.append(start)
        start = s.find(motif, start + 1)
    return out


def gc(s: Any) -> float:
    """The share of G and C among all letters; 0.0 for "" (featurekit.gc_fraction)."""
    return featurekit.gc_fraction(_string("gc", s))


def fold_mfe(s: Any) -> float:
    """ViennaRNA's minimum free energy of `s` folded alone, T read as U."""
    s = _string("fold_mfe", s)
    try:
        import RNA  # noqa: F401
    except ImportError:
        raise _fail("fold_mfe", "ViennaRNA (import RNA) is not installed") from None
    return featurekit.fold_mfe(s)


def hash64(purpose: Any, s: Any) -> int:
    """BLAKE2b-64 of the UTF-8 bytes of `s`, personalised by `purpose` (1 to 16 ASCII
    characters), little-endian (featurekit.hash64)."""
    purpose = _string("hash64", purpose, "purpose")
    if not (purpose.isascii() and 0 < len(purpose) <= 16):
        raise _fail("hash64", "purpose must be 1 to 16 ASCII characters")
    return featurekit.hash64(purpose, _string("hash64", s))


def hex16(n: Any) -> str:
    """n as 16 lower-case hex digits; n in 0 .. 2**64 - 1."""
    if isinstance(n, bool) or not isinstance(n, int) or not 0 <= n < 2 ** 64:
        raise _fail("hex16", "n must be an integer in 0 .. 2**64 - 1")
    return format(n, "016x")


def _generator(name: str, keys: Any) -> Any:
    if not (isinstance(keys, list) and len(keys) <= MAX_LIST
            and all(isinstance(k, str) for k in keys)):
        raise _fail(name, "keys must be a list of strings")
    return rng.derive(0, *keys)


def rng_normal(keys: Any, n: Any) -> list[float]:
    """n standard normal values from core.rng.derive(0, *keys)."""
    n = _count("rng_normal", n)
    return _generator("rng_normal", keys).standard_normal(n).tolist()


def rng_uniform(keys: Any, n: Any) -> list[float]:
    """n uniform values in [0, 1) from core.rng.derive(0, *keys)."""
    n = _count("rng_uniform", n)
    return _generator("rng_uniform", keys).random(n).tolist()


def _math(name: str, fn: Callable[[float], Any], valid: Callable[[float], bool],
          domain: str) -> Callable[[Any], Any]:
    def call(x: Any) -> Any:
        x = _real(name, x)
        if not (math.isfinite(x) and valid(x)):
            raise _fail(name, f"x = {x!r} is outside the domain ({domain})")
        try:
            return fn(x)
        except OverflowError:
            raise _fail(name, f"the result for x = {x!r} overflows") from None
    call.__name__ = name
    call.__doc__ = f"{name}(x) for x {domain}."
    return call


log = _math("log", math.log, lambda x: x > 0, "x > 0")
exp = _math("exp", math.exp, lambda x: True, "finite")
sqrt = _math("sqrt", math.sqrt, lambda x: x >= 0, "x >= 0")
floor = _math("floor", math.floor, lambda x: True, "finite")       # returns an int

BUILTINS: dict[str, Callable[..., Any]] = {
    "encode": encode, "revcomp": revcomp, "find_all": find_all, "gc": gc, "fold_mfe": fold_mfe,
    "hash64": hash64, "hex16": hex16, "rng_normal": rng_normal, "rng_uniform": rng_uniform,
    "log": log, "exp": exp, "sqrt": sqrt, "floor": floor}
CONSTANTS: dict[str, Any] = {"STOP_CODONS": featurekit.STOP_CODONS}
