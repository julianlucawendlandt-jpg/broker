"""Rows and bins of a set of units, and the identity-keyed memo the caches use."""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from ...types import ReplicatedCounts, View

# --- Identity-keyed memo ----------------------------------------------------------------------


class _IdentityLRU:
    """A small LRU keyed by object identities. The keyed objects are kept alive with the entry,
    so an id in a key can never be reused while the entry exists."""

    def __init__(self, size: int):
        self.size, self._d = size, OrderedDict()

    def get(self, key: tuple, make: Callable[[], Any], keep: tuple = ()) -> Any:
        hit = self._d.get(key)
        if hit is not None:
            self._d.move_to_end(key)
            return hit[1]
        value = make()
        self._d[key] = (keep, value)
        if len(self._d) > self.size:
            self._d.popitem(last=False)
        return value

    def discard(self, drop: Callable[[tuple], bool]) -> None:
        """Remove every entry whose key satisfies `drop`."""
        for key in [k for k in self._d if drop(k)]:
            del self._d[key]

    def __len__(self) -> int:
        return len(self._d)


_LAYOUTS = _IdentityLRU(256)


# --- Layout of a set of units: rows (positions) and bins --------------------------------------


@dataclass(frozen=True, eq=False)
class Layout:
    """Rows are the positions of the selected units in unit order; bins are numbered globally
    and increase along the rows, so units and bins are contiguous runs of rows."""
    seg: np.ndarray        # unit index per row
    pos: np.ndarray        # position per row
    bins: np.ndarray       # global bin index per row
    bin_unit: np.ndarray   # unit index per bin
    n_units: int
    n_bins: int
    starts: np.ndarray     # first row of every unit
    bin_starts: np.ndarray  # first row of every bin
    ds_rows: np.ndarray    # row index into the dataset's concatenated positions

    @property
    def identity_bins(self) -> bool:
        """True when every row is its own bin (bin width 1)."""
        return self.n_bins == len(self.seg)


def layout(ds: ReplicatedCounts, unit_ids: Sequence[str], bin_map: Any) -> Layout:
    """Rows and bins of the units (cached by the identity of the units and the BinMap)."""
    ids = tuple(unit_ids)
    return _LAYOUTS.get((id(ds.units), ids, id(bin_map)), lambda: _layout(ds, ids, bin_map),
                        keep=(ds.units, bin_map))


def _first_rows(labels: np.ndarray) -> np.ndarray:
    """Index of the first row of every run of equal labels."""
    if len(labels) == 0:
        return np.zeros(0, np.int64)
    return np.flatnonzero(np.concatenate([[True], labels[1:] != labels[:-1]]))


def _layout(ds: ReplicatedCounts, unit_ids: Sequence[str], bin_map: Any) -> Layout:
    idx = np.array([ds.unit_index[u] for u in unit_ids], dtype=np.int64)
    lengths = np.array([ds.units[k].length for k in idx], dtype=np.int64)
    seg = np.repeat(np.arange(len(unit_ids)), lengths)
    starts = _first_rows(seg)
    pos = np.arange(len(seg)) - starts[seg] if len(seg) else np.zeros(0, np.int64)
    ds_rows = ds.row_offsets[idx][seg] + pos if len(seg) else np.zeros(0, np.int64)
    if bin_map is None or getattr(bin_map, "w", 1) == 1 and all(
            len(bin_map.widths[u]) == n for u, n in zip(unit_ids, lengths, strict=True)):
        bins, bin_unit = np.arange(len(seg)), seg
    else:
        counts = np.array([len(bin_map.widths[u]) for u in unit_ids], dtype=np.int64)
        offsets = np.concatenate([[0], np.cumsum(counts)[:-1]]) if len(counts) else counts
        bins = np.concatenate([bin_map.bin_of[u] + o
                               for u, o in zip(unit_ids, offsets, strict=True)]) \
            if len(idx) else np.zeros(0, np.int64)
        bin_unit = np.repeat(np.arange(len(unit_ids)), counts)
    bins = np.asarray(bins, dtype=np.int64)
    return Layout(seg=seg, pos=pos, bins=bins, bin_unit=np.asarray(bin_unit, dtype=np.int64),
                  n_units=len(unit_ids), n_bins=int(len(bin_unit)), starts=starts,
                  bin_starts=_first_rows(bins), ds_rows=ds_rows)


def view_layout(view: View) -> tuple[Layout, np.ndarray]:
    """The layout of a view and its position counts per row."""
    lay = layout(view.dataset, view.unit_ids, view.bin_map)
    return lay, view.row_counts(lay.ds_rows).astype(np.float64)


def _layout_from_bins(seg: np.ndarray, bin_of: np.ndarray) -> Layout:
    """A Layout for rows given only their unit and global bin (both contiguous)."""
    n_units = int(seg.max()) + 1 if len(seg) else 0
    n_bins = int(bin_of.max()) + 1 if len(bin_of) else 0
    bin_unit = np.zeros(n_bins, dtype=np.int64)
    bin_unit[bin_of] = seg
    return Layout(seg=seg, pos=np.zeros_like(seg), bins=bin_of, bin_unit=bin_unit,
                  n_units=n_units, n_bins=n_bins, starts=_first_rows(seg),
                  bin_starts=_first_rows(bin_of), ds_rows=np.zeros_like(seg))
