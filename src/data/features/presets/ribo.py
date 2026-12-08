"""Layer 2: the default feature spec of the Ribo-seq / TCP-seq adapter (`ribo.default`).

Moved unchanged from `data.adapters.ribo` (separation spec 4.3). The feature rules reproduce
the legacy `analysis/recoverability/features.py` (DA-03); the one difference is `in_uorf`,
legacy CATEGORICAL(1) with -1, here BINARY with 0, which gives the same design-matrix column.

The functions read one mapping of params: the loader params (`cds_extension`, `pos_max`,
`structure`) and the feature params (`stratum_width`, `sw_half`, `gc_half`).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from core import rng

from ... import featurekit as fk
from ...adapters.ribo import RiboRaw
from ...contracts import FeatureSet, HypothesisDef, UnitRecord
from ...featurekit import STOP_CODONS, encode
from ..base import register

START_CODONS = ("ATG", "TTG", "CTG", "GTG", "ACG", "AAG", "AGG", "ATA", "ATC", "ATT")
START_HALF = 2                     # a start codon at s marks positions s-2 .. s+2
AHEAD = (5, 20)                    # paired column 1: mean of p[i+5 .. i+20]
DG_AHEAD = 12                      # dG column 1: g[i + 12]
STRATUM_PROBS = (0.2, 0.4, 0.6, 0.8)

PARAM_DEFAULTS: dict[str, Any] = {      # the feature params (separation spec 5.1)
    "stratum_width": 10,
    "sw_half": 10,
    "gc_half": 20,
}
# The feature-owned analysis defaults (separation spec 7.2).
ANALYSIS_DEFAULTS: dict[str, Any] = {
    "baseline_covariates": ("dist_aug", "dist_5p"),
    "strata": "dist",
    "prior_sd": 1.0,
}


# --- Features (per unit) -----------------------------------------------------------------------

def positional(msi: int, L: int, params: Mapping[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    """(dist_aug, dist_5p): clip(msi - i, -(2 + E), pos_max) + 2 + E and min(i, pos_max)."""
    e, pos_max = int(params["cds_extension"]), int(params["pos_max"])
    i = np.arange(L)
    return np.clip(msi - i, -(2 + e), pos_max) + 2 + e, np.minimum(i, pos_max)


def nt1(seq: str, L: int) -> np.ndarray:
    return encode(seq)[:L]


def kmer(seq: str, L: int, k: int) -> np.ndarray:
    """Base-4 code of x[i - k//2 .. i + k//2]; -1 if the window leaves the sequence or holds a
    -1. Uses bases after the window."""
    x, h = encode(seq), k // 2
    out = np.full(max(len(x), L), -1, dtype=np.int64)
    if len(x) >= k:
        w = np.lib.stride_tricks.sliding_window_view(x, k)
        codes = w @ (4 ** np.arange(k - 1, -1, -1, dtype=np.int64))
        out[h:h + len(w)] = np.where((w >= 0).all(axis=1), codes, -1)
    return out[:L]


def sliding_window(seq: str, L: int, half: int) -> np.ndarray:
    """(L, 2 half + 1): column j (offset o = j - half) holds 4 j + x[i + o], or -1 outside the
    sequence or for an unknown base."""
    x = encode(seq)
    i = np.arange(L)[:, None]
    j = np.arange(2 * half + 1)[None, :]
    src = i + j - half
    ok = (src >= 0) & (src < len(x))
    b = np.where(ok, x[np.clip(src, 0, len(x) - 1)], -1)
    return np.where(b >= 0, 4 * j + b, -1).astype(np.int64)


def start_context(seq: str, msi: int, L: int) -> tuple[np.ndarray, ...]:
    """(start, m3, p4, kozak). For every start codon at s in 0..msi, positions s-2..s+2 get its
    level; for ATG also m3 = x[s-3], p4 = x[s+3] (when they exist) and kozak = 2 - ([m3 in
    {A, G}] + [p4 = G]) when both exist. Later starts overwrite earlier ones."""
    x = encode(seq)
    start, m3, p4, koz = (np.full(L, -1, dtype=np.int64) for _ in range(4))
    for s in range(min(msi + 1, len(seq) - 2)):
        codon = seq[s:s + 3]
        if codon not in START_CODONS:
            continue
        lo, hi = max(0, s - START_HALF), min(L, s + START_HALF + 1)
        if lo >= hi:
            continue
        start[lo:hi] = START_CODONS.index(codon)
        if codon == "ATG":
            a3 = int(x[s - 3]) if s >= 3 else -1
            a4 = int(x[s + 3]) if s + 3 < len(x) else -1
            if a3 >= 0:
                m3[lo:hi] = a3
            if a4 >= 0:
                p4[lo:hi] = a4
            if a3 >= 0 and a4 >= 0:
                koz[lo:hi] = 2 - (int(a3 in (0, 2)) + int(a4 == 2))
    return start, m3, p4, koz


def uorf(seq: str, msi: int, L: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(nuaug, in_uorf, raw uorf_geom (L x 2)) from the ATGs at j < msi and the first in-frame
    stop after each: nuaug = min(#ATGs with j + 3 <= i, 3); in_uorf = 1 from j + 3 up to the
    stop's end (to L without a stop); uorf_geom around j = (ln(1 + codons), ln(1 + gap))."""
    nu = np.zeros(L, dtype=np.int64)
    inside = np.zeros(L, dtype=np.int64)
    geom = np.zeros((L, 2), dtype=np.float64)
    for j in range(msi):
        if seq[j:j + 3] != "ATG":
            continue
        stop, k = None, j + 3
        while k + 3 <= len(seq):
            if seq[k:k + 3] in STOP_CODONS:
                stop = k
                break
            k += 3
        if j + 3 < L:
            nu[j + 3:] += 1
        end = stop + 3 if stop is not None else L
        inside[j + 3:min(end, L)] = 1
        lo, hi = max(0, j - START_HALF), min(L, j + START_HALF + 1)
        n_codons = (stop - j) // 3 if stop is not None else (len(seq) - j) // 3
        gap = msi - (stop + 3) if stop is not None and stop + 3 <= msi else 0
        geom[lo:hi, 0] = np.log1p(n_codons)
        geom[lo:hi, 1] = np.log1p(max(gap, 0))
    return np.minimum(nu, 3), inside, geom


def _window_mean(v: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    """mean of v[lo:hi] per entry (NaN where the window is empty)."""
    c = np.concatenate([[0.0], np.cumsum(v, dtype=np.float64)])
    n = hi - lo
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(n > 0, (c[hi] - c[lo]) / np.maximum(n, 1), np.nan)


def gc_local(seq: str, L: int, half: int) -> np.ndarray:
    """Fraction of G or C in seq[max(0, i - half) .. i + half]."""
    gc = np.isin(encode(seq), (1, 2)).astype(np.float64)
    i = np.arange(L)
    return _window_mean(gc, np.maximum(0, i - half), np.minimum(len(gc), i + half + 1))


def structure_columns(paired: Any, dG: Any, L: int) -> tuple[np.ndarray, np.ndarray]:
    """paired (L x 2) = (p[i], mean of p[i+5 .. i+20] within the sequence, NaN if empty);
    dG (L x 2) = (g[i], g[min(i + 12, n - 1)])."""
    p, g = np.asarray(paired, dtype=np.float64), np.asarray(dG, dtype=np.float64)
    n, i = len(p), np.arange(L)
    ahead = _window_mean(p, np.minimum(i + AHEAD[0], n), np.minimum(i + AHEAD[1] + 1, n))
    return (np.stack([p[:L], ahead], axis=1),
            np.stack([g[:L], g[np.minimum(i + DG_AHEAD, len(g) - 1)]], axis=1))


def strata(records: Sequence[UnitRecord], gc: Sequence[np.ndarray],
           params: Mapping[str, Any]) -> dict[str, list[np.ndarray]]:
    """dist = (clip(msi - i, -10, pos_max) // W + 20) * 1000 + min(i, pos_max) // W;
    dist_gc = dist * 10 + the quantile code (0.2, 0.4, 0.6, 0.8) of the local GC fraction."""
    w, pos_max = int(params["stratum_width"]), int(params["pos_max"])
    dist = []
    for r in records:
        i = np.arange(r.length)
        dist.append((np.clip(r.anchor - i, -10, pos_max) // w + 20) * 1000
                    + np.minimum(i, pos_max) // w)
    return {"dist": dist,
            "dist_gc": fk.combine_codes(dist, fk.quantile_codes(gc, STRATUM_PROBS), 10)}


def features(raw: RiboRaw, records: Sequence[UnitRecord],
             params: Mapping[str, Any]) -> FeatureSet:
    """Covariates dist_aug, dist_5p; hypotheses nt1, k3, k5, sw, start, m3, p4, kozak, nuaug,
    in_uorf, uorf_geom, and paired and dG unless structure is "none"; strata dist, dist_gc."""
    e, pos_max = int(params["cds_extension"]), int(params["pos_max"])
    sw_half, gc_half = int(params["sw_half"]), int(params["gc_half"])
    ids = [r.id for r in records]
    cols: dict[str, list] = {k: [] for k in (
        "dist_aug", "dist_5p", "nt1", "k3", "k5", "sw", "start", "m3", "p4", "kozak", "nuaug",
        "in_uorf", "uorf_geom", "gc", "paired", "dG")}
    for r in records:
        seq, msi, L = r.meta["seq"], int(r.meta["msi"]), int(r.length)
        da, d5 = positional(msi, L, params)
        cols["dist_aug"].append(da)
        cols["dist_5p"].append(d5)
        cols["nt1"].append(nt1(seq, L))
        cols["k3"].append(kmer(seq, L, 3))
        cols["k5"].append(kmer(seq, L, 5))
        cols["sw"].append(sliding_window(seq, L, sw_half))
        for name, v in zip(("start", "m3", "p4", "kozak"), start_context(seq, msi, L),
                           strict=True):
            cols[name].append(v)
        for name, v in zip(("nuaug", "in_uorf", "uorf_geom"), uorf(seq, msi, L), strict=True):
            cols[name].append(v)
        cols["gc"].append(gc_local(seq, L, gc_half))
        if params["structure"] != "none":
            paired, dg = structure_columns(*raw.structure[r.id], L)    # type: ignore[index]
            cols["paired"].append(paired)
            cols["dG"].append(dg)
    covariates = {"dist_aug": fk.categorical(cols["dist_aug"], pos_max + 3 + e, ids),
                  "dist_5p": fk.categorical(cols["dist_5p"], pos_max + 1, ids)}
    hypotheses = {
        "nt1": fk.categorical(cols["nt1"], 4, ids),
        "k3": fk.categorical(cols["k3"], 4 ** 3, ids),
        "k5": fk.categorical(cols["k5"], 4 ** 5, ids),
        "sw": fk.multi_categorical(cols["sw"], 4 * (2 * sw_half + 1), ids),
        "start": fk.categorical(cols["start"], len(START_CODONS), ids),
        "m3": fk.categorical(cols["m3"], 4, ids),
        "p4": fk.categorical(cols["p4"], 4, ids),
        "kozak": fk.categorical(cols["kozak"], 3, ids),
        "nuaug": fk.categorical(cols["nuaug"], 4, ids),
        "in_uorf": fk.binary(cols["in_uorf"], ids),
        "uorf_geom": fk.continuous(fk.scale_nonzero(cols["uorf_geom"]), ids),
    }
    if params["structure"] != "none":
        hypotheses["paired"] = fk.continuous(fk.standardize(cols["paired"])[0], ids)
        hypotheses["dG"] = fk.continuous(fk.standardize(cols["dG"])[0], ids)
    return FeatureSet(covariates=covariates, hypotheses=hypotheses,
                      strata=strata(records, cols["gc"], params))


# --- Catalog -----------------------------------------------------------------------------------

def _pattern_plant(name: str, components: Sequence[str]):
    """One standard normal value per level from derive(0, "plant", name, component), centred
    (sw: within each offset's 4 levels), scaled to a log-rate with population sd delta."""
    def plant(ds: Any, delta: float) -> dict[str, np.ndarray]:
        return {c: fk.pattern(ds.feature(c), delta, rng.derive(0, "plant", name, c),
                              group_size=4 if c == "sw" else None) for c in components}
    return plant


def _zeros_plus(components: Sequence[str], given: Mapping[str, Any]):
    """The listed components get the given coefficients (functions of delta); the rest 0."""
    def plant(ds: Any, delta: float) -> dict[str, np.ndarray]:
        out = {c: np.zeros(ds.feature(c).n_columns) for c in components}
        out.update({c: np.asarray(f(delta), dtype=np.float64) for c, f in given.items()})
        return out
    return plant


AUG = ("start", "m3", "p4", "kozak")
CATALOG: tuple[tuple[str, tuple, str, tuple, Any, str], ...] = (
    ("S1", ("nt1",), "dist", (), "pattern", "single nucleotide at the position"),
    ("S3", ("k3",), "dist", (), "pattern", "3-mer centred on the position"),
    ("S5", ("k5",), "dist", (), "pattern", "5-mer centred on the position"),
    ("SW", ("sw",), "dist", (), "pattern", "sliding sequence window"),
    ("AUG", AUG, "dist", (), {"kozak": lambda d: (d, 0.0, -d)}, "start codon context"),
    ("UORF", ("nuaug", "in_uorf", "uorf_geom"), "dist", AUG, {"in_uorf": lambda d: (d,)},
     "upstream ORFs beyond their start codons"),
    ("ST", ("paired", "dG"), "dist_gc", (), {"paired": lambda d: (0.0, d)}, "RNA structure"),
    ("ST_paired", ("paired",), "dist_gc", (), {"paired": lambda d: (0.0, d)}, "base pairing"),
    ("ST_dG", ("dG",), "dist_gc", (), {"dG": lambda d: (0.0, d)}, "local folding energy"),
)


def catalog(params: Mapping[str, Any], available: Any) -> list[HypothesisDef]:
    """The catalog entries whose components, extra baseline and stratum are all `in`
    available (any container)."""
    out = []
    for name, comps, stratum, extra, plant, text in CATALOG:
        if not all(c in available for c in (*comps, *extra, stratum)):
            continue
        fn = _pattern_plant(name, comps) if plant == "pattern" else _zeros_plus(comps, plant)
        out.append(HypothesisDef(name=name, components=comps, stratum=stratum,
                                 extra_baseline=extra, plant=fn, description=text))
    return out


# --- The feature spec ---------------------------------------------------------------------------

class RiboDefault:
    name = "ribo.default"
    version = "1.0.0"
    adapter = "ribo"
    unit_contract = "builtin:ribo:1.0.0"
    kind = "builtin"
    param_defaults: Mapping[str, Any] = PARAM_DEFAULTS
    analysis_defaults: Mapping[str, Any] = ANALYSIS_DEFAULTS

    def check_params(self, params: Mapping[str, Any]) -> list[str]:
        return []

    def features(self, raw: RiboRaw, records: Sequence[UnitRecord],
                 loader_params: Mapping[str, Any], params: Mapping[str, Any]) -> FeatureSet:
        return features(raw, records, {**loader_params, **params})

    def catalog(self, loader_params: Mapping[str, Any], params: Mapping[str, Any],
                available: Any) -> list[HypothesisDef]:
        return catalog({**loader_params, **params}, available)


SPEC = register(RiboDefault(), default=True)
