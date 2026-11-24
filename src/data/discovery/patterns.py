"""What the pattern-finding discovery modules share (discovery modules spec 6 and 7): sequences as
symbol codes, positional windows, k-mer matrices, the cross-replicate gain of a grouping from
its sufficient statistics, and the walk that returns the best non-redundant candidates.

Nothing here knows an alphabet, a symbol or a frame (the design rule, IA-1): symbols are codes
0 .. A - 1 of whatever `DiscoveryData.alphabet` holds, A for anything else, and positions count
from the sequence start or end as the adapter's units stage gives them (IA-7). Values follow
`learned.score_artifact` exactly, so a candidate's artifact reproduces what it was scored on.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from scipy import sparse

from ..adapters.utils.discovery import Budget, DiscoveryData, RedundancyFilter, redundancy_order
from ..adapters.utils.learned import encode
from ..adapters.utils.unitset import unit_ids64
from .objectives import group_gain

_TABLE_LIMIT = 1 << 22          # k-mer codes up to this many are indexed by a table, not sorting


# --- Sequences and windows ---------------------------------------------------------------------

def encode_all(sequences: Sequence[str], alphabet: str) -> tuple[np.ndarray, np.ndarray]:
    """(codes (n, longest) int16 padded with the unknown code len(alphabet), lengths (n,))."""
    lengths = np.array([len(s) for s in sequences], dtype=np.int64)
    flat = encode("".join(sequences), alphabet)
    out = np.full((len(lengths), int(lengths.max(initial=0))), len(alphabet), dtype=np.int16)
    rows = np.repeat(np.arange(len(lengths)), lengths)
    cols = np.arange(len(flat)) - np.repeat(np.cumsum(lengths) - lengths, lengths)
    out[rows, cols] = flat
    return out, lengths


@dataclass(frozen=True)
class Window:
    """A positional window: the whole sequence (anchor "all"), or [start, end) counted from the
    start (0 <= start < end) or from the end (start < end <= 0), as `learned.window_of`."""
    anchor: str
    start: int = 0
    end: int = 0

    @property
    def label(self) -> str:
        return "all" if self.anchor == "all" else f"{self.anchor}[{self.start},{self.end}]"

    @property
    def artifact(self) -> dict[str, Any] | None:
        return None if self.anchor == "all" else {"anchor": self.anchor, "start": self.start,
                                                 "end": self.end}


def window_codes(codes: np.ndarray, lengths: np.ndarray, window: Window, unknown: int
                 ) -> tuple[np.ndarray, np.ndarray]:
    """(the window's codes (n, width), unknown outside each unit's window; each unit's window
    length, clipped to its sequence as `learned.window_of` clips)."""
    if window.anchor == "all":
        return codes, lengths
    width = window.end - window.start
    sub = np.full((len(codes), width), unknown, dtype=codes.dtype)
    if window.anchor == "start":
        part = codes[:, window.start:window.end]
        sub[:, :part.shape[1]] = part
        return sub, np.clip(lengths - window.start, 0, width)
    first = lengths + window.start                          # may be negative
    index = first[:, None] + np.arange(width)
    inside = (index >= 0) & (index < (lengths + window.end)[:, None])
    rows, cols = np.nonzero(inside)
    sub[rows, cols] = codes[rows, index[rows, cols]]
    return sub, np.maximum(lengths + window.end, 0) - np.maximum(first, 0)


def placements(sub: np.ndarray, k: int, unknown: int) -> tuple[np.ndarray, ...]:
    """(unit, start, code) of every k-mer of known symbols in the rows of `sub`; code =
    sum_j symbol_j * unknown^(k - 1 - j)."""
    n_starts = sub.shape[1] - k + 1
    if n_starts <= 0:
        empty = np.zeros(0, dtype=np.int64)
        return empty, empty, empty
    code = np.zeros((len(sub), n_starts), dtype=np.int64)
    known = np.ones((len(sub), n_starts), dtype=bool)
    for j in range(k):
        column = sub[:, j:j + n_starts]
        known &= column < unknown
        code = code * unknown + column
    unit, start = np.nonzero(known)
    return unit, start, code[unit, start]


@dataclass(frozen=True)
class KmerMatrix:
    counts: sparse.csc_matrix       # (units, k-mers) overlapping counts
    codes: np.ndarray               # (k-mers,) the k-mer codes, ascending
    valid: np.ndarray               # (units,) bool: the window holds at least one placement


def kmer_matrix(sub: np.ndarray, window_lengths: np.ndarray, k: int, unknown: int
                ) -> KmerMatrix:
    """The k-mer counts of every unit's window; units whose window is shorter than k are not
    valid (their value is NaN, as `score_artifact` gives)."""
    unit, _, code = placements(sub, k, unknown)
    if unknown ** k <= _TABLE_LIMIT:
        present = np.bincount(code, minlength=unknown ** k) > 0
        codes = np.flatnonzero(present)
        index = (np.cumsum(present) - 1)[code]
    else:
        codes, index = np.unique(code, return_inverse=True)
    counts = sparse.csr_matrix((np.ones(len(unit), dtype=np.int32), (unit, index)),
                               shape=(len(sub), len(codes))).tocsc()
    return KmerMatrix(counts=counts, codes=codes.astype(np.int64),
                      valid=np.asarray(window_lengths) >= k)


def pattern_name(code: int, k: int, alphabet: str) -> str:
    out = []
    for _ in range(k):
        code, symbol = divmod(code, len(alphabet))
        out.append(alphabet[symbol])
    return "".join(reversed(out))


def pattern_code(pattern: str, alphabet: str) -> int:
    out = 0
    for symbol in pattern:
        out = out * len(alphabet) + alphabet.index(symbol)
    return out


# --- Scores ------------------------------------------------------------------------------------

def parts_of(data: DiscoveryData) -> tuple[np.ndarray, bool]:
    """(the reads (parts, units, bins) every gain is computed over, cross-replicate): each
    replicate, or with one replicate its two folds by unit id parity (`objectives`'s rule 2).
    With `data.groups`, the folds go by group id parity, so the units of one group (the runs of
    one case) always fall into the same fold."""
    if data.counts is None:
        raise ValueError("this discovery module needs the profiles (counts)")
    counts = np.asarray(data.counts, dtype=np.float64)
    if counts.shape[0] >= 2:
        return counts, True
    keys = data.unit_keys if data.groups is None else data.groups
    fold = (unit_ids64(keys.tolist()) % np.uint64(2)).astype(bool)
    return np.stack([counts[0] * ~fold[:, None], counts[0] * fold[:, None]]), False


def sums_of(indicator: sparse.spmatrix, parts: np.ndarray) -> np.ndarray:
    """(parts, columns, bins): the reads of the units in each indicator column."""
    return np.stack([np.asarray(indicator.T @ p) for p in parts])


def level_cells(matrix: KmerMatrix, parts: np.ndarray, aggregate: str) -> np.ndarray:
    """(parts, k-mers, levels, bins): the reads of the valid units at each level of each k-mer's
    value, levels {0, 1} for presence and {0, 1, 2, 3+} for count."""
    valid = parts * matrix.valid[None, :, None]
    total = valid.sum(axis=1)[:, None, :]
    if aggregate == "presence":
        cuts = [(1, None)]
    else:
        cuts = [(1, 1), (2, 2), (3, None)]
    levels = []
    for lo, hi in cuts:
        x = matrix.counts.copy()
        x.data = ((x.data >= lo) & ((x.data <= hi) if hi is not None else True)).astype(
            np.float64)
        levels.append(sums_of(x, valid))
    return np.stack([total - sum(levels)] + levels, axis=2)


def scores(cells: np.ndarray, model_of: np.ndarray, base_of: np.ndarray) -> np.ndarray:
    """The gain per read (nats) of every batch entry of `cells` (parts, ..., cells, bins)."""
    gain, reads = group_gain(cells, model_of, base_of)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(reads > 0, gain / np.where(reads > 0, reads, 1.0), np.nan)


def presence_scores(matrix: KmerMatrix, parts: np.ndarray) -> np.ndarray:
    """The gain per read of grouping units by each k-mer's presence (the seed score)."""
    return scores(level_cells(matrix, parts, "presence"), np.arange(2), np.zeros(2, np.int64))


# --- Choosing candidates -----------------------------------------------------------------------

@dataclass(frozen=True)
class Tested:
    """A pattern that passed the support filter, with its score (gain per read, nats)."""
    key: str
    score: float
    support: int                    # units with a value > 0
    ref: Any                        # where the module finds its values again


def choose(tested: Sequence[Tested], values: Callable[[Tested], np.ndarray], n_units: int,
           params: dict[str, Any], budget: Budget, rng: np.random.Generator) -> list[Tested]:
    """The best `budget.max_candidates` of the tested patterns with score > min_gain, walked by
    score (ties by key) and dropping each whose values correlate above dedupe_rho with a kept
    one (EC-08's rule on up to 20,000 units drawn with `rng`)."""
    positive = [t for t in tested if t.score > params["min_gain"]]
    walk = RedundancyFilter(n_units, params["dedupe_rho"], rng)
    kept: list[Tested] = []
    for step, j in enumerate(redundancy_order([t.score for t in positive],
                                              [t.key for t in positive])):
        if len(kept) == budget.max_candidates:
            break
        if step % 256 == 0:
            budget.check()
        if walk.offer(positive[j].key, values(positive[j])).kept:
            kept.append(positive[j])
    return kept


def column_values(matrix: KmerMatrix, column: int, aggregate: str) -> np.ndarray:
    """One k-mer's artifact values per unit: count or presence, NaN where not valid."""
    out = np.where(matrix.valid, 0.0, np.nan)
    start, end = matrix.counts.indptr[column], matrix.counts.indptr[column + 1]
    rows = matrix.counts.indices[start:end]
    out[rows] = matrix.counts.data[start:end] if aggregate == "count" else 1.0
    return out


def schema_property(kind: str, description: str, *, minimum: float | None = None,
                    maximum: float | None = None, enum: Sequence[str] | None = None
                    ) -> dict[str, Any]:
    out: dict[str, Any] = {"type": kind, "description": description}
    if minimum is not None:
        out["minimum"] = minimum
    if maximum is not None:
        out["maximum"] = maximum
    if enum is not None:
        out["enum"] = list(enum)
    return out
