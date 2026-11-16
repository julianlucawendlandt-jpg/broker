"""The discovery module `kmer_assoc` (discovery modules spec section 6): single k-mers whose
presence or count in a positional window is associated with the profiles.

Every k-mer that occurs in a window is scored by the cross-replicate gain per read of grouping
units by its value (presence {0, 1}, count {0, 1, 2, 3+}) over the pooled baseline, from
sufficient statistics: one sparse unit x k-mer matrix per window and k gives every group's bin
sums at once. The best non-redundant k-mers are returned as `kmer_set` artifacts of one k-mer.
"""
from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any

import numpy as np

from ..adapters.utils.discovery import (Budget, Candidate, CandidateSet, DiscoveryData,
                                        DiscoveryModuleInfo)
from .patterns import (KmerMatrix, Tested, Window, choose, column_values, encode_all,
                       kmer_matrix, level_cells, parts_of, pattern_name, schema_property, scores,
                       window_codes)

NAME, VERSION = "kmer_assoc", "0.1.0"
LEVELS = {"presence": 2, "count": 4}
PARAMS_SCHEMA = {"type": "object", "additionalProperties": False, "properties": {
    "k_min": schema_property("integer", "Shortest k-mer length", minimum=1, maximum=10),
    "k_max": schema_property("integer", "Longest k-mer length (at least k_min)", minimum=1,
                             maximum=10),
    "window_len": schema_property("integer", "Window length in symbols; 0 scores the whole "
                                  "sequence only", minimum=0, maximum=10_000),
    "window_stride": schema_property("integer", "Symbols between window starts; 0 is the window "
                                     "length (no overlap)", minimum=0, maximum=10_000),
    "anchors": schema_property("string", "Where windows are counted from",
                               enum=("start", "end", "both")),
    "max_windows": schema_property("integer", "Windows per anchor, nearest the anchor first",
                                   minimum=1, maximum=200),
    "aggregates": schema_property("string", "Which values of a k-mer are scored",
                                  enum=("presence", "count", "both")),
    "min_support": schema_property("integer", "Fewest units with the k-mer, and without it",
                                   minimum=1, maximum=1_000_000),
    "min_gain": schema_property("number", "Smallest gain per read (nats) a candidate needs, "
                                "exclusive", minimum=0, maximum=1),
    "dedupe_rho": schema_property("number", "A candidate correlating above this |Spearman rho| "
                                  "with a better one is not returned", minimum=0.5, maximum=1.0),
}}
DEFAULTS = {"k_min": 3, "k_max": 6, "window_len": 0, "window_stride": 0, "anchors": "both",
            "max_windows": 40, "aggregates": "both", "min_support": 100, "min_gain": 0.0,
            "dedupe_rho": 0.95}
DESCRIPTION = ("Single k-mers whose presence or count in a positional window is associated with "
               "the profiles: every k-mer is scored by the cross-replicate gain of grouping "
               "units by its value; the best non-redundant ones are returned.")
SCORE_DESCRIPTION = "Cross-replicate gain per read (nats) from grouping units by this pattern"


def windows(lengths: np.ndarray, params: Mapping[str, Any]) -> list[Window]:
    """The whole sequence, then per anchor up to max_windows windows of window_len symbols every
    window_stride symbols, nearest the anchor first, while some unit holds a k_min-mer there."""
    out = [Window("all")]
    size = params["window_len"]
    if size == 0:
        return out
    stride = params["window_stride"] or size
    longest = int(lengths.max(initial=0))
    anchors = ("start", "end") if params["anchors"] == "both" else (params["anchors"],)
    for anchor in anchors:
        for j in range(params["max_windows"]):
            offset = j * stride
            if longest < offset + params["k_min"]:
                break
            out.append(Window("start", offset, offset + size) if anchor == "start"
                       else Window("end", -(offset + size), -offset))
    return out


class Scored:
    """Every (window, k, k-mer, aggregate) that passed the support filter, with its score."""

    def __init__(self, data: DiscoveryData, params: Mapping[str, Any], budget: Budget):
        if params["k_min"] > params["k_max"]:
            raise ValueError("k_min is above k_max")
        parts, self.cross_replicate = parts_of(data)
        unknown = len(data.alphabet)
        codes, lengths = encode_all(data.sequences, data.alphabet)
        aggregates = (("presence", "count") if params["aggregates"] == "both"
                      else (params["aggregates"],))
        self.windows = windows(lengths, params)
        self.matrices: list[tuple[Window, int, KmerMatrix]] = []
        self.tested: list[Tested] = []
        self.n_kmers_seen = self.n_tested = 0
        for window in self.windows:
            sub, window_lengths = window_codes(codes, lengths, window, unknown)
            for k in range(params["k_min"], params["k_max"] + 1):
                budget.check()
                found = kmer_matrix(sub, window_lengths, k, unknown)
                support = np.diff(found.counts.indptr)
                n_valid = int(found.valid.sum())
                self.n_kmers_seen += len(found.codes)
                self.n_tested += len(found.codes) * len(aggregates)
                keep = np.flatnonzero((support >= params["min_support"])
                                      & (support <= n_valid - params["min_support"]))
                matrix = KmerMatrix(found.counts[:, keep], found.codes[keep], found.valid)
                index = len(self.matrices)
                self.matrices.append((window, k, matrix))
                for aggregate in aggregates:
                    levels = LEVELS[aggregate]
                    gains = scores(level_cells(matrix, parts, aggregate), np.arange(levels),
                                   np.zeros(levels, dtype=np.int64))
                    self.tested += [
                        Tested(key=f"kmer:{pattern_name(int(code), k, data.alphabet)}"
                                   f"@{window.label}#{aggregate}",
                               score=float(gains[j]), support=int(support[keep[j]]),
                               ref=(index, j, aggregate))
                        for j, code in enumerate(matrix.codes)]

    def values(self, t: Tested) -> np.ndarray:
        index, column, aggregate = t.ref
        return column_values(self.matrices[index][2], column, aggregate)

    def candidate(self, t: Tested, alphabet: str) -> Candidate:
        index, column, aggregate = t.ref
        window, k, matrix = self.matrices[index]
        kmer = pattern_name(int(matrix.codes[column]), k, alphabet)
        artifact = {"kind": "kmer_set", "schema": 1, "k": k, "kmers": [kmer], "mode": aggregate}
        if window.artifact is not None:
            artifact["window"] = window.artifact
        return Candidate(canonical_key=t.key, artifact=artifact,
                         label=f"k-mer {kmer} in {window.label} ({aggregate})", score=t.score,
                         support=t.support)


class KmerAssocModule:
    def __init__(self) -> None:
        self.info = DiscoveryModuleInfo(
            name=NAME, version=VERSION, uses_profiles=True,
            artifact_kinds=frozenset({"kmer_set"}), params_schema=PARAMS_SCHEMA,
            defaults=DEFAULTS, description=DESCRIPTION, score_description=SCORE_DESCRIPTION)

    def extract(self, data: DiscoveryData, params: Mapping[str, Any], budget: Budget,
                rng: np.random.Generator) -> CandidateSet:
        started = time.monotonic()
        params = {**DEFAULTS, **params}
        scored = Scored(data, params, budget)
        kept = choose(scored.tested, scored.values, len(data.unit_keys), params, budget, rng)
        return CandidateSet(tuple(scored.candidate(t, data.alphabet) for t in kept), {
            "n_windows": len(scored.windows), "n_kmers_seen": scored.n_kmers_seen,
            "n_tested": scored.n_tested, "n_support_pass": len(scored.tested),
            "n_positive": sum(t.score > params["min_gain"] for t in scored.tested),
            "cross_replicate": int(scored.cross_replicate),
            "seconds": round(time.monotonic() - started, 3)})
