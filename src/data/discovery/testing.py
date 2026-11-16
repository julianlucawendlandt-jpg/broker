"""The test doubles of discovery spec 11.1: modules that satisfy the contract without being
discovery algorithms.

- `FixedDiscoveryModule` returns given candidate sets in call order (and records each call's
  data), for contract, apply, API and end-to-end tests.
- `RandomKmerDiscoveryModule` never sees profiles: random k-mers, for the `blind` scheme.
- `PlantedOracleDiscoveryModule` ranks every k-mer by |Spearman rho| between its count and the
  unit's mean bin index: deliberately greedy supervised selection, the reference of the
  calibration harness.
"""
from __future__ import annotations

import itertools
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import numpy as np
from scipy import stats

from ..adapters.utils.discovery import (Budget, Candidate, CandidateSet, DiscoveryData,
                                        DiscoveryModuleInfo, MergedCandidate)
from ..adapters.utils.learned import ALPHABET, KNOWN_KINDS, encode

VERSION = "0.1.0"
NO_PARAMS: Mapping[str, Any] = {"type": "object", "properties": {},
                                "additionalProperties": False}


def kmer_name(code: int, k: int) -> str:
    return "".join(ALPHABET[(code >> (2 * (k - 1 - j))) & 3] for j in range(k))


def kmer_candidate(kmer: str, *, score: float = 0.0, support: int = 0) -> Candidate:
    """A candidate counting one k-mer over the whole sequence, keyed "kmer:<KMER>"."""
    return Candidate(canonical_key=f"kmer:{kmer}",
                     artifact={"kind": "kmer_set", "schema": 1, "k": len(kmer), "kmers": [kmer],
                               "mode": "count"},
                     label=f"k-mer {kmer}", score=float(score), support=int(support))


#: What the service's `test_fixed` module returns on every call (end-to-end tests).
FIXED_SET = CandidateSet((kmer_candidate("CTGAC"), kmer_candidate("ATGAT"),
                          kmer_candidate("GCGCG")))


def kmer_counts(sequences: Sequence[str], k: int, budget: Budget | None = None) -> np.ndarray:
    """(units, 4^k) overlapping counts of every k-mer; k-mers with an unknown base are not
    counted."""
    out = np.zeros((len(sequences), 4 ** k), dtype=np.int32)
    powers = 4 ** np.arange(k - 1, -1, -1, dtype=np.int64)
    for row, seq in enumerate(sequences):
        if budget is not None and row % 4096 == 0:
            budget.check()
        x = encode(seq).astype(np.int64)
        if len(x) < k:
            continue
        codes = np.lib.stride_tricks.sliding_window_view(x, k)
        known = np.all(codes < 4, axis=1)
        out[row] = np.bincount(codes[known] @ powers, minlength=4 ** k)
    return out


class FixedDiscoveryModule:
    """Returns `per_call[i]` on its i-th call (the last set once they run out) and records the
    data of every call in `calls`."""

    def __init__(self, per_call: Sequence[CandidateSet], *, uses_profiles: bool = True,
                 name: str = "test_fixed", version: str = VERSION,
                 merge: Callable[[Sequence[CandidateSet]], list[MergedCandidate]] | None = None):
        if not per_call:
            raise ValueError("FixedDiscoveryModule needs at least one candidate set")
        self.info = DiscoveryModuleInfo(
            name=name, version=version, uses_profiles=uses_profiles,
            artifact_kinds=KNOWN_KINDS, params_schema=NO_PARAMS, defaults={},
            description="Test double: returns fixed candidate sets in call order.",
            score_description="The score given with each fixed candidate")
        self.per_call = list(per_call)
        self.calls: list[DiscoveryData] = []
        if merge is not None:
            self.merge = merge

    def extract(self, data: DiscoveryData, params: Mapping[str, Any], budget: Budget,
                rng: np.random.Generator) -> CandidateSet:
        self.calls.append(data)
        return self.per_call[min(len(self.calls), len(self.per_call)) - 1]


def _kmer_schema(n: int, k: int) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    schema = {"type": "object", "additionalProperties": False, "properties": {
        "n": {"type": "integer", "minimum": 1, "maximum": 2000,
              "description": "candidates returned"},
        "k": {"type": "integer", "minimum": 3, "maximum": 8, "description": "k-mer length"}}}
    return schema, {"n": n, "k": k}


class RandomKmerDiscoveryModule:
    """n distinct k-mers drawn from `rng`; never sees profiles (scheme `blind`)."""

    def __init__(self, n: int = 10, k: int = 5, *, name: str = "test_random_kmer"):
        schema, defaults = _kmer_schema(n, k)
        self.info = DiscoveryModuleInfo(
            name=name, version=VERSION, uses_profiles=False, artifact_kinds=frozenset(
                {"kmer_set"}), params_schema=schema, defaults=defaults,
            description="Test double: random k-mers, chosen without profiles.",
            score_description="None (always 0): the k-mers are drawn at random")

    def extract(self, data: DiscoveryData, params: Mapping[str, Any], budget: Budget,
                rng: np.random.Generator) -> CandidateSet:
        n, k = int(params["n"]), int(params["k"])
        counts = kmer_counts(data.sequences, k, budget)
        codes = rng.choice(4 ** k, size=min(n, 4 ** k), replace=False)
        return CandidateSet(tuple(kmer_candidate(kmer_name(int(c), k),
                                                 support=int((counts[:, c] > 0).sum()))
                                  for c in codes))


def mean_bin_index(counts: np.ndarray) -> np.ndarray:
    """Per unit: the read-weighted mean bin index over all replicates; NaN without reads."""
    pooled = counts.sum(axis=0).astype(np.float64)             # (units, bins)
    total = pooled.sum(axis=1)
    index = pooled @ np.arange(pooled.shape[1], dtype=np.float64)
    out = np.full(len(total), np.nan)
    np.divide(index, total, out=out, where=total > 0)
    return out


def abs_spearman(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """|Spearman rho| of every column of x with y (ties averaged); 0 for a constant column."""
    rx = stats.rankdata(x, axis=0)
    ry = stats.rankdata(y)
    rx -= rx.mean(axis=0)
    ry -= ry.mean()
    norms = np.sqrt((rx ** 2).sum(axis=0) * (ry ** 2).sum())
    out = np.zeros(x.shape[1])
    np.divide(np.abs(ry @ rx), norms, out=out, where=norms > 0)
    return out


class PlantedOracleDiscoveryModule:
    """The top n k-mers by |Spearman rho| between k-mer count and mean bin index over the units
    with reads."""

    def __init__(self, k: int = 5, n: int = 10, *, name: str = "test_planted_oracle"):
        schema, defaults = _kmer_schema(n, k)
        self.info = DiscoveryModuleInfo(
            name=name, version=VERSION, uses_profiles=True, artifact_kinds=frozenset(
                {"kmer_set"}), params_schema=schema, defaults=defaults,
            description="Test double: the k-mers most correlated with the mean bin index.",
            score_description="|Spearman rho| of the k-mer count with the mean bin index")

    def extract(self, data: DiscoveryData, params: Mapping[str, Any], budget: Budget,
                rng: np.random.Generator) -> CandidateSet:
        assert data.counts is not None, "the oracle uses profiles"
        n, k = int(params["n"]), int(params["k"])
        y = mean_bin_index(data.counts)
        keep = ~np.isnan(y)
        counts = kmer_counts(data.sequences, k, budget)[keep]
        budget.check()
        rho = abs_spearman(counts, y[keep]) if keep.sum() > 1 else np.zeros(4 ** k)
        budget.check()
        order = sorted(range(4 ** k), key=lambda c: (-rho[c], c))
        return CandidateSet(tuple(
            kmer_candidate(kmer_name(c, k), score=float(rho[c]),
                           support=int((counts[:, c] > 0).sum()))
            for c in itertools.islice(order, n)), diagnostics={"units_ranked": int(keep.sum())})
