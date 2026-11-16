"""The discovery module `gapped_pair` (discovery modules spec section 7): ordered pairs of k-mers
whose arrangement, the spacing between them or the spacing modulo m, adds to the association
beyond the two k-mers being present.

Seeds are the best single k-mers by whole-sequence presence (the `kmer_assoc` score). For every
ordered seed pair (a, b) and spacing constraint, units are grouped finely by (a present, b
present, the constraint holds) and coarsely by (a present, b present); the score is the
incremental gain of the fine over the coarse grouping, so single k-mer effects score nothing.
v1 scores the whole sequence and presence only (open point M-1).
"""
from __future__ import annotations

import time
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np
from scipy import sparse

from ..adapters.utils.discovery import (Budget, Candidate, CandidateSet, DiscoveryData,
                                        DiscoveryModuleInfo)
from .patterns import (Tested, choose, encode_all, kmer_matrix, parts_of, pattern_name,
                       placements, presence_scores, schema_property, scores, sums_of)

NAME, VERSION = "gapped_pair", "0.1.0"
PARAMS_SCHEMA = {"type": "object", "additionalProperties": False, "properties": {
    "k": schema_property("integer", "Length of both patterns", minimum=1, maximum=8),
    "seed_top": schema_property("integer", "Single k-mers used as the first and second pattern",
                                minimum=2, maximum=200),
    "seed_by": schema_property("string", "How the single k-mers are ranked (support: the most "
                               "frequent)", enum=("gain", "support")),
    "gap_max": schema_property("integer", "Largest spacing considered, in symbols", minimum=0,
                               maximum=1000),
    "gap_block": schema_property("integer", "Width of the spacing ranges tested", minimum=1,
                                 maximum=1000),
    "max_modulus": schema_property("integer", "Largest modulus of the spacing (0: none, else "
                                   "2 .. max_modulus, every residue)", minimum=0, maximum=12),
    "min_support": schema_property("integer", "Fewest units with the pair, and without it",
                                   minimum=1, maximum=1_000_000),
    "min_gain": schema_property("number", "Smallest incremental gain per read (nats) a "
                                "candidate needs, exclusive", minimum=0, maximum=1),
    "dedupe_rho": schema_property("number", "A candidate correlating above this |Spearman rho| "
                                  "with a better one is not returned", minimum=0.5, maximum=1.0),
}}
DEFAULTS = {"k": 3, "seed_top": 40, "seed_by": "gain", "gap_max": 30, "gap_block": 5,
            "max_modulus": 4, "min_support": 100, "min_gain": 0.0, "dedupe_rho": 0.95}
DESCRIPTION = ("Ordered pairs of k-mers whose spacing, or spacing modulo m, is associated with "
               "the profiles beyond both k-mers being present: scored by the incremental "
               "cross-replicate gain over grouping by the two k-mers alone.")
SCORE_DESCRIPTION = "Gain per read (nats) of the arrangement beyond both patterns being present"
FINE_MODEL = np.arange(5)               # cells: neither, b only, a only, both not held, held
FINE_BASE = np.array([0, 1, 2, 3, 3])   # the coarse grouping by (a present, b present)
_MAX_JOINED = 1 << 22                   # occurrence pairs expanded at once
_JOINS_KEPT = 8                         # seeds whose occurrence pairs stay cached


@dataclass(frozen=True)
class Constraint:
    gap_min: int
    gap_max: int
    modulus: int | None = None
    residue: int | None = None

    @property
    def label(self) -> str:
        found = f"[{self.gap_min},{self.gap_max}]"
        return found if self.modulus is None else f"{found}%{self.modulus}={self.residue}"

    def holds(self, gaps: np.ndarray) -> np.ndarray:
        ok = (gaps >= self.gap_min) & (gaps <= self.gap_max)
        return ok if self.modulus is None else ok & (gaps % self.modulus == self.residue)


def constraints(params: Mapping[str, Any]) -> list[Constraint]:
    """Blocks of gap_block spacings, the full range 0 .. gap_max, then every residue of every
    modulus 2 .. max_modulus over the full range."""
    top, width = params["gap_max"], params["gap_block"]
    out = [Constraint(lo, min(lo + width - 1, top)) for lo in range(0, top + 1, width)]
    out.append(Constraint(0, top))
    out += [Constraint(0, top, m, r) for m in range(2, params["max_modulus"] + 1)
            for r in range(m)]
    return list(dict.fromkeys(out))


class Occurrences:
    """Every occurrence of a seed, sorted by unit and start."""

    def __init__(self, unit: np.ndarray, start: np.ndarray, seed: np.ndarray, width: int):
        order = np.lexsort((start, unit))
        self.unit, self.start, self.seed = unit[order], start[order], seed[order]
        self.width = width                       # above every start
        self.key = self.unit * width + self.start

    def after(self, a: int, k: int, gap_max: int) -> tuple[np.ndarray, ...]:
        """(unit, b, gap) of every seed occurrence b starting gap symbols (0 .. gap_max) after
        the end of an occurrence of seed a, one row per occurrence pair."""
        mine = np.flatnonzero(self.seed == a)
        out = []
        for chunk in np.array_split(mine, max(1, len(mine) * (gap_max + 1) // _MAX_JOINED + 1)):
            end = (self.unit[chunk] + 1) * self.width           # b lies in a's unit
            lo = np.searchsorted(self.key, np.minimum(self.key[chunk] + k, end))
            hi = np.searchsorted(self.key, np.minimum(self.key[chunk] + k + gap_max + 1, end))
            n = hi - lo
            first = np.repeat(lo - np.cumsum(n) + n, n) + np.arange(n.sum())
            source = np.repeat(chunk, n)
            out.append((self.unit[source], self.seed[first],
                        self.start[first] - self.start[source] - k))
        return tuple(np.concatenate(x) for x in zip(*out, strict=True))


class Scored:
    """Every (a, b, constraint) that passed the support filter, with its incremental score.
    Seeds are numbered by rank; `presence` is (units, seeds)."""

    def __init__(self, data: DiscoveryData, params: Mapping[str, Any], budget: Budget):
        parts, self.cross_replicate = parts_of(data)
        k, unknown, n = params["k"], len(data.alphabet), len(data.unit_keys)
        codes, self.lengths = encode_all(data.sequences, data.alphabet)
        self.k, self.gap_max = k, params["gap_max"]
        matrix = kmer_matrix(codes, self.lengths, k, unknown)
        budget.check()
        support = np.diff(matrix.counts.indptr)
        ok = np.flatnonzero((support >= params["min_support"])
                            & (support <= int(matrix.valid.sum()) - params["min_support"]))
        rank = (-presence_scores(matrix, parts)[ok] if params["seed_by"] == "gain"
                else -support[ok].astype(np.float64))
        chosen = ok[np.lexsort((matrix.codes[ok], rank))[:params["seed_top"]]]
        self.names = [pattern_name(int(c), k, data.alphabet) for c in matrix.codes[chosen]]
        presence = matrix.counts[:, chosen].copy()
        presence.data[:] = 1.0
        unit, start, code = placements(codes, k, unknown)
        rank_of = {int(c): j for j, c in enumerate(matrix.codes[chosen])}
        is_seed = np.isin(code, matrix.codes[chosen])
        self.occurrences = Occurrences(unit[is_seed], start[is_seed],
                                       np.array([rank_of[int(c)] for c in code[is_seed]],
                                                dtype=np.int64), codes.shape[1] + 1)
        self._joins: OrderedDict[int, tuple[np.ndarray, ...]] = OrderedDict()
        self.constraints = constraints(params)
        n_seeds, n_constraints = len(chosen), len(self.constraints)
        spread = sparse.kron(sparse.identity(n_seeds, format="csr"), sparse.csr_matrix(
            np.array([c.holds(np.arange(self.gap_max + 1)) for c in self.constraints],
                     dtype=np.float64).T), format="csr")    # (seeds x gaps, seeds x constraints)
        # units shorter than a constraint's span have no value (label -1): left out
        spans = [2 * k + c.gap_min for c in self.constraints]
        long = {s: parts * (self.lengths >= s)[None, :, None] for s in set(spans)}
        n_long = {s: int((self.lengths >= s).sum()) for s in long}
        single = {s: sums_of(presence, x) for s, x in long.items()}           # (P, seeds, B)
        self.tested: list[Tested] = []
        self.n_tested = n_seeds * n_seeds * n_constraints
        for a in range(n_seeds):
            budget.check()
            unit, b, gap = self.after(a)
            pairs = sparse.csr_matrix((np.ones(len(unit)), (unit, b * (self.gap_max + 1) + gap)),
                                      shape=(n, n_seeds * (self.gap_max + 1)))
            held = (pairs @ spread).tocsc()            # (units, seeds x constraints)
            held.data = (held.data > 0).astype(np.float64)
            held.eliminate_zeros()
            held_sums = sums_of(held, parts).reshape(len(parts), n_seeds, n_constraints, -1)
            held_support = np.diff(held.indptr).reshape(n_seeds, n_constraints)
            both = presence.multiply(presence[:, [a]]).tocsc()
            pair = {s: sums_of(both, x) for s, x in long.items()}
            cells = np.zeros((len(parts), n_seeds, n_constraints, 5, parts.shape[2]))
            for c, s in enumerate(spans):
                inside = held_sums[:, :, c]
                cells[:, :, c, 4] = inside
                cells[:, :, c, 3] = pair[s] - inside
                cells[:, :, c, 2] = single[s][:, [a]] - pair[s]
                cells[:, :, c, 1] = single[s] - pair[s]
                cells[:, :, c, 0] = (long[s].sum(axis=1)[:, None] - single[s][:, [a]]
                                     - single[s] + pair[s])
            found = scores(cells, FINE_MODEL, FINE_BASE)
            for b_, c in np.ndindex(n_seeds, n_constraints):
                count = int(held_support[b_, c])
                if params["min_support"] <= count <= n_long[spans[c]] - params["min_support"]:
                    self.tested.append(Tested(
                        key=f"gpair:{self.names[a]}>{self.names[b_]}"
                            f"{self.constraints[c].label}@all#presence",
                        score=float(found[b_, c]), support=count, ref=(a, b_, c)))

    def after(self, a: int) -> tuple[np.ndarray, ...]:
        """`Occurrences.after` for seed a, the last few seeds' kept."""
        if a not in self._joins:
            self._joins[a] = self.occurrences.after(a, self.k, self.gap_max)
            if len(self._joins) > _JOINS_KEPT:
                self._joins.popitem(last=False)
        self._joins.move_to_end(a)
        return self._joins[a]

    def values(self, t: Tested) -> np.ndarray:
        """The pair's presence per unit (NaN for units shorter than its span)."""
        a, b, c = t.ref
        unit, second, gap = self.after(a)
        hit = (second == b) & self.constraints[c].holds(gap)
        out = np.where(self.lengths >= 2 * self.k + self.constraints[c].gap_min, 0.0, np.nan)
        out[unit[hit]] = 1.0
        return out

    def candidate(self, t: Tested) -> Candidate:
        a, b, c = t.ref
        rule = self.constraints[c]
        artifact = {"kind": "gapped_pair", "schema": 1, "a": self.names[a], "b": self.names[b],
                    "gap_min": rule.gap_min, "gap_max": rule.gap_max, "modulus": rule.modulus,
                    "residue": rule.residue, "aggregate": "presence"}
        spacing = f"gap {rule.gap_min}..{rule.gap_max}" + (
            "" if rule.modulus is None else f", mod {rule.modulus} = {rule.residue}")
        return Candidate(canonical_key=t.key, artifact=artifact,
                         label=f"{self.names[a]} then {self.names[b]}, {spacing}",
                         score=t.score, support=t.support)


class GappedPairModule:
    def __init__(self) -> None:
        self.info = DiscoveryModuleInfo(
            name=NAME, version=VERSION, uses_profiles=True,
            artifact_kinds=frozenset({"gapped_pair"}), params_schema=PARAMS_SCHEMA,
            defaults=DEFAULTS, description=DESCRIPTION, score_description=SCORE_DESCRIPTION)

    def extract(self, data: DiscoveryData, params: Mapping[str, Any], budget: Budget,
                rng: np.random.Generator) -> CandidateSet:
        started = time.monotonic()
        params = {**DEFAULTS, **params}
        scored = Scored(data, params, budget)
        kept = choose(scored.tested, scored.values, len(data.unit_keys), params, budget, rng)
        n_seeds = len(scored.names)
        return CandidateSet(tuple(scored.candidate(t) for t in kept), {
            "n_seeds": n_seeds, "n_pairs": n_seeds * n_seeds,
            "n_constraints": len(scored.constraints), "n_tested": scored.n_tested,
            "n_support_pass": len(scored.tested),
            "n_positive": sum(t.score > params["min_gain"] for t in scored.tested),
            "cross_replicate": int(scored.cross_replicate),
            "seconds": round(time.monotonic() - started, 3)})
