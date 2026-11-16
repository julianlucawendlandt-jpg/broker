"""Layer 1: helpers every adapter uses to encode sequences, build core Features, standardise
continuous columns, derive stratum codes and plant effects. Per-unit inputs are sequences of
arrays, one per unit.

The helpers for unit-level properties crossed with the position (`window_codes`, `crossed`,
`by_fraction`, `trend_plant`) and the sequence hashes came from the MPRA adapter; stored adapters
use them too (docs/ADAPTER_BUILDER_SPEC_CHANGES.md, AB-05)."""
from __future__ import annotations

import hashlib
from collections.abc import Sequence
from typing import Any

import numpy as np

from core import rng
from core.types import Feature

from .contracts import ContractViolation

BASES = {"A": 0, "C": 1, "G": 2, "T": 3}
STOP_CODONS = ("TAA", "TAG", "TGA")


def encode(seq: str) -> np.ndarray:
    """Base codes: A 0, C 1, G 2, T 3, anything else -1."""
    return np.array([BASES.get(c, -1) for c in seq], dtype=np.int64)


def gc_fraction(seq: str) -> float:
    """The share of G and C among all characters; 0.0 for an empty sequence."""
    return float(np.isin(encode(seq), (1, 2)).mean()) if seq else 0.0


def fold_mfe(seq: str) -> float:
    """Minimum free energy (kcal/mol) of the sequence folded alone, T read as U (ViennaRNA,
    imported here, so only when used)."""
    import RNA
    return float(RNA.fold(seq.replace("T", "U"))[1])


# --- Sequence hashes ---------------------------------------------------------------------------

def hash64(purpose: str, seq: str) -> int:
    """64-bit BLAKE2b of the sequence's UTF-8 bytes, personalised by `purpose` (at most 16 ASCII
    bytes), little-endian. Not rng.stable_hash, whose JSON encoding of the keys makes it about
    five times slower."""
    digest = hashlib.blake2b(seq.encode("utf-8"), digest_size=8,
                             person=purpose.encode("ascii")).digest()
    return int.from_bytes(digest, "little")


def hash_bucket(purpose: str, seq: str, n: int) -> str:
    """"g" + hash64(purpose, seq) mod n, zero-padded to the digits of n - 1."""
    width = len(str(n - 1))
    return f"g{hash64(purpose, seq) % n:0{width}d}"


# --- Unit-level properties crossed with the position -------------------------------------------

def window_codes(seq: str, width: int, last: bool = True) -> np.ndarray:
    """Codes of the last (or, with last False, the first) `width` bases: 4 j + base for the j-th
    of them, -1 for an unknown base or where the sequence is shorter than the window."""
    x = encode(seq)
    x = x[-width:] if last else x[:width]
    pad = np.full(width - len(x), -1, dtype=np.int64)
    x = np.concatenate([pad, x] if last else [x, pad])
    return np.where(x >= 0, 4 * np.arange(width) + x, -1)


def crossed(codes: Sequence[np.ndarray], n_codes: int, n_positions: int,
            unit_ids: Sequence[str]) -> Feature:
    """Unit-level codes (one array of m codes per unit) crossed with the position: level
    code * P + position, -1 for a code of -1. CATEGORICAL for m = 1, else MULTI_CATEGORICAL
    with (P, m) values."""
    f = np.arange(n_positions)[:, None]
    values = [np.where(np.asarray(c)[None, :] >= 0, np.asarray(c)[None, :] * n_positions + f, -1)
              for c in codes]
    levels = n_codes * n_positions
    if values and values[0].shape[1] == 1:
        return categorical([v[:, 0] for v in values], levels, unit_ids)
    return multi_categorical(values, levels, unit_ids)


def by_fraction(values: Sequence[float], n_positions: int, unit_ids: Sequence[str],
                standardise: bool = True, *, missing: bool = False) -> Feature:
    """A continuous unit-level property (standardised over the units unless `standardise` is
    False) as CONTINUOUS(P): row f holds the value in column f. With `missing` (and no
    standardisation), a NaN value makes the unit NaN everywhere: a unit without a value."""
    v = np.asarray(values, dtype=np.float64)
    z = standardize([v])[0][0] if standardise else v
    return continuous([x * np.eye(n_positions) for x in z], unit_ids, missing=missing)


def _name(unit_ids: Sequence[str] | None, k: int) -> str:
    return f"unit {unit_ids[k]!r}" if unit_ids is not None else f"unit {k}"


def _check_levels(per_unit: Sequence[Any], levels: int, what: str,
                  unit_ids: Sequence[str] | None) -> list[np.ndarray]:
    out, problems = [], []
    for k, v in enumerate(per_unit):
        a = np.asarray(v)
        if a.size and a.dtype.kind not in "iu":
            problems.append(f"{what}: {_name(unit_ids, k)} holds non-integer values")
            continue
        a = a.astype(np.int64)
        for idx in np.argwhere((a < -1) | (a >= levels)):
            problems.append(f"{what}: {_name(unit_ids, k)}, position {int(idx[0])}: value "
                            f"{int(a[tuple(idx)])} outside -1..{levels - 1}")
        out.append(a)
    if problems:
        raise ContractViolation(problems)
    return out


def categorical(per_unit: Sequence[Any], levels: int,
                unit_ids: Sequence[str] | None = None) -> Feature:
    """CATEGORICAL(levels) Feature; ContractViolation naming every value outside -1..levels-1
    (by unit and position)."""
    return Feature(kind="CATEGORICAL", values=tuple(
        _check_levels(per_unit, levels, "categorical", unit_ids)), levels=int(levels))


def multi_categorical(per_unit: Sequence[Any], levels: int,
                      unit_ids: Sequence[str] | None = None) -> Feature:
    """MULTI_CATEGORICAL(levels) Feature from one (L, m) integer array per unit."""
    return Feature(kind="MULTI_CATEGORICAL", values=tuple(
        _check_levels(per_unit, levels, "multi_categorical", unit_ids)), levels=int(levels))


def binary(per_unit: Sequence[Any], unit_ids: Sequence[str] | None = None) -> Feature:
    """BINARY Feature; ContractViolation for values other than 0 and 1."""
    problems = [f"binary: {_name(unit_ids, k)} holds values other than 0 and 1"
                for k, v in enumerate(per_unit)
                if not np.all((np.asarray(v) == 0) | (np.asarray(v) == 1))]
    if problems:
        raise ContractViolation(problems)
    return Feature(kind="BINARY", values=tuple(np.asarray(v).astype(np.int64) for v in per_unit))


def continuous(per_unit: Sequence[Any], unit_ids: Sequence[str] | None = None, *,
               missing: bool = False) -> Feature:
    """CONTINUOUS Feature from one (L, k) float array per unit; ContractViolation for NaN or
    infinite values, except, with `missing`, a unit that is NaN everywhere (a unit without a
    value, discovery spec 5.4)."""
    arrays = [np.asarray(v, dtype=np.float64) for v in per_unit]
    problems = [f"continuous: {_name(unit_ids, k)} holds NaN or infinite values"
                for k, a in enumerate(arrays) if not np.all(np.isfinite(a))
                and not (missing and np.all(np.isnan(a)))]
    if problems:
        raise ContractViolation(problems)
    return Feature(kind="CONTINUOUS", values=tuple(arrays))


def _pooled(per_unit: Sequence[Any]) -> tuple[list[np.ndarray], np.ndarray, bool]:
    arrays = [np.asarray(v, dtype=np.float64) for v in per_unit]
    flat = arrays and arrays[0].ndim == 1
    cols = [a.reshape(len(a), -1) for a in arrays]
    pooled = np.concatenate(cols) if cols else np.zeros((0, 1))
    return cols, pooled, bool(flat)


def standardize(per_unit: Sequence[Any]) -> tuple[list[np.ndarray], np.ndarray, np.ndarray]:
    """(per_unit, mean, sd): NaN replaced by its column's mean over all units, then every column
    z-scored with the population sd; a column with sd 0 is divided by 1. Shapes are kept."""
    cols, pooled, flat = _pooled(per_unit)
    mean = np.nanmean(pooled, axis=0) if len(pooled) else np.zeros(pooled.shape[1])
    filled = np.where(np.isnan(pooled), mean, pooled)
    sd = filled.std(axis=0)
    sd = np.where(sd > 0, sd, 1.0)
    out, start = [], 0
    for c in cols:
        part = (filled[start:start + len(c)] - mean) / sd
        out.append(part.ravel() if flat else part)
        start += len(c)
    return out, mean, sd


def scale_nonzero(per_unit: Sequence[Any]) -> list[np.ndarray]:
    """per_unit divided by the population sd of all its non-zero entries, pooled over units and
    columns (divided by 1 if that sd is 0 or there are fewer than 2 such entries)."""
    arrays = [np.asarray(v, dtype=np.float64) for v in per_unit]
    nz = np.concatenate([a[a != 0].ravel() for a in arrays]) if arrays else np.zeros(0)
    sd = float(nz.std()) if len(nz) >= 2 else 0.0
    sd = sd if sd > 0 else 1.0
    return [a / sd for a in arrays]


def quantile_codes(per_unit: Sequence[Any], probs: Sequence[float]) -> list[np.ndarray]:
    """Integer codes: edges = numpy.quantile (linear) of all values pooled; code =
    searchsorted(edges, value, side="left")."""
    arrays = [np.asarray(v, dtype=np.float64) for v in per_unit]
    edges = np.quantile(np.concatenate(arrays), list(probs))
    return [np.searchsorted(edges, a, side="left").astype(np.int64) for a in arrays]


def combine_codes(a: Sequence[Any], b: Sequence[Any], base: int) -> list[np.ndarray]:
    """a * base + b per position."""
    return [np.asarray(x, dtype=np.int64) * int(base) + np.asarray(y, dtype=np.int64)
            for x, y in zip(a, b, strict=True)]


# --- Plants ------------------------------------------------------------------------------------

def linear_effect(feature: Feature, coefficients: Any) -> list[np.ndarray]:
    """Per unit, the log-rate a coefficient vector adds through the feature's design columns
    (the value of X b at every position)."""
    coef = np.asarray(coefficients, dtype=np.float64).reshape(-1)
    out = []
    for v in feature.values:
        if feature.kind == "BINARY":
            out.append(coef[0] * v.astype(np.float64))
        elif feature.kind in ("CATEGORICAL", "MULTI_CATEGORICAL"):
            e = np.where(v >= 0, coef[np.clip(v, 0, None)], 0.0)
            out.append(e.sum(axis=1) if e.ndim == 2 else e)
        else:
            out.append(v.reshape(len(v), -1) @ coef)
    return out


def pattern(feature: Feature, delta: float, gen: np.random.Generator,
            group_size: int | None = None) -> np.ndarray:
    """A random effect pattern of size delta: one standard normal value per column, centred
    (within consecutive groups of `group_size` columns if given, else over all columns), then
    scaled so that the log-rate it adds has population sd `delta` over all positions of the
    feature. A pattern that adds a constant log-rate everywhere is the zero vector."""
    b = gen.standard_normal(feature.n_columns)
    if group_size:
        g = b.reshape(-1, group_size)
        b = (g - g.mean(axis=1, keepdims=True)).ravel()
    else:
        b = b - b.mean()
    return scale_effect(feature, b, delta)


def scale_effect(feature: Feature, coefficients: Any, delta: float) -> np.ndarray:
    """The coefficients scaled so that the log-rate they add through the feature has population
    sd `delta` over all positions of the feature; the zero vector if that log-rate is constant."""
    b = np.asarray(coefficients, dtype=np.float64).reshape(-1)
    effect = np.concatenate(linear_effect(feature, b)) if feature.values else np.zeros(0)
    sd = float(effect.std()) if len(effect) else 0.0
    constant = sd <= 1e-12 * max(1.0, float(np.abs(effect).max(initial=0.0)))   # rounding only
    return np.zeros_like(b) if constant else b * (float(delta) / sd)


def trend_plant(name: str, components: Sequence[str]):
    """The plant (ds, delta) -> {component: coefficients} of a shift of the reads towards the
    higher positions, for features crossed with the position. Per component, column
    (code, f) gets s_code * (f - (P - 1) / 2), with P the length of the first unit; s = 1 for a
    single code, else one standard normal value per code from derive(0, "plant", name,
    component), centred within each group of 4 consecutive codes (the 4 bases of a window
    position) when the number of codes is a multiple of 4, else over all codes; scaled to a
    log-rate with population sd delta (scale_effect)."""
    def plant(ds: Any, delta: float) -> dict[str, np.ndarray]:
        P = ds.units[0].length if ds.units else 1
        trend = np.arange(P) - (P - 1) / 2
        out = {}
        for c in components:
            f = ds.feature(c)
            n_codes = f.n_columns // P
            s = np.ones(1)
            if n_codes > 1:
                g = rng.derive(0, "plant", name, c).standard_normal(n_codes)
                g = g.reshape(-1, 4) if n_codes % 4 == 0 else g.reshape(1, -1)
                s = (g - g.mean(axis=1, keepdims=True)).ravel()
            out[c] = scale_effect(f, np.kron(s, trend), delta)
        return out
    return plant
