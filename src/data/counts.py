"""Layer 1: long count tables to per-unit arrays, accounting for every read."""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

import numpy as np

from .contracts import LongCounts, ReadAccount, UnitRecord


def densify(longs: Iterable[LongCounts], records: Sequence[UnitRecord],
            dropped_ids: Iterable[str]) -> tuple[dict[str, np.ndarray], ReadAccount]:
    """The LongCounts of one (replicate, channel), possibly from several files, as
    ({unit_id: int64 array of the unit's length}, ReadAccount).

    Every row goes to exactly one place: assigned (unit kept, 0 <= position < length),
    out_of_window (unit kept, position outside the window), dropped_unit (unit in dropped_ids),
    unknown_unit (otherwise). Rows of the same (unit, position) from different files add up."""
    index = {r.id: k for k, r in enumerate(records)}
    lengths = np.array([int(r.length) for r in records], dtype=np.int64)
    offsets = np.concatenate([[0], np.cumsum(lengths)]).astype(np.int64)
    flat = np.zeros(int(offsets[-1]), dtype=np.int64)
    dropped = set(dropped_ids)
    acc = ReadAccount()
    for lc in longs:
        unit = np.array([index.get(u, -1) for u in lc.unit_ids.tolist()], dtype=np.int64)
        kept = unit >= 0
        in_window = kept & (lc.positions >= 0) & (
            lc.positions < np.where(kept, lengths[np.maximum(unit, 0)], 0))
        is_dropped = ~kept & np.isin(lc.unit_ids, list(dropped)) if dropped else \
            np.zeros(len(unit), dtype=bool)
        c = lc.counts
        np.add.at(flat, offsets[unit[in_window]] + lc.positions[in_window], c[in_window])
        acc = acc + ReadAccount(total=int(c.sum()), assigned=int(c[in_window].sum()),
                                out_of_window=int(c[kept & ~in_window].sum()),
                                unknown_unit=int(c[~kept & ~is_dropped].sum()),
                                dropped_unit=int(c[is_dropped].sum()))
    arrays = {r.id: flat[offsets[k]:offsets[k + 1]].copy() for k, r in enumerate(records)}
    return arrays, acc


def stack(arrays: Mapping[str, np.ndarray], records: Sequence[UnitRecord]) -> tuple:
    """The arrays in record order; zeros for a unit without an entry."""
    return tuple(np.asarray(arrays[r.id], dtype=np.int64) if r.id in arrays
                 else np.zeros(int(r.length), dtype=np.int64) for r in records)
