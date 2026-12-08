"""Layer 3: look at a loaded dataset before any feature exists (separation spec 7.1).

`unit_table` is the units as a table: id, group, length, anchor, then every `meta` key in
sorted order, a mapping value flattened one level into "<key>.<subkey>" columns. `profile`
summarises the units, the replicates, the load QC and every column.

Invariant I-2: nothing here reads the count arrays per position (`qc.load_report` uses per-unit
totals only), the adapter's raw read, or any feature, and nothing takes a feature selection. So
nothing here can depend on outcomes.
"""
from __future__ import annotations

import json
import math
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from . import qc
from .contracts import LoadedDataset, QCReport

FIXED = ("id", "group", "length", "anchor")
TYPES = ("bool", "int", "float", "text", "json")
MAX_LEVELS = 50                         # a column with at most this many values lists them


@dataclass(frozen=True)
class Column:
    name: str
    type: str                           # one of TYPES


@dataclass(frozen=True)
class UnitTable:
    columns: tuple                      # Column
    rows: tuple                         # one tuple per unit, None where a unit lacks the key

    def page(self, offset: int, limit: int, names: Sequence[str] | None = None) -> UnitTable:
        """Rows [offset, offset + limit) of the columns `names` (all if None, in table order);
        KeyError naming an unknown column."""
        index = {c.name: k for k, c in enumerate(self.columns)}
        wanted = list(names) if names else [c.name for c in self.columns]
        unknown = [n for n in wanted if n not in index]
        if unknown:
            raise KeyError(f"unknown columns {unknown}; columns: {list(index)}")
        cols = [index[n] for n in wanted]
        return UnitTable(columns=tuple(self.columns[k] for k in cols),
                         rows=tuple(tuple(r[k] for k in cols)
                                    for r in self.rows[offset:offset + limit]))


@dataclass(frozen=True)
class ColumnProfile:
    name: str
    type: str
    n_missing: int
    n_distinct: int
    numeric: Mapping[str, float] | None       # min, q1, median, q3, max (int, float)
    text_length: Mapping[str, float] | None   # min, median, max (text)
    values: tuple | None                      # ((value, count), ...) when n_distinct <= 50


@dataclass(frozen=True)
class DatasetProfile:
    n_units: int
    n_groups: int
    units_per_group: Mapping[str, float]      # min, median, max
    replicates: tuple                         # (id, kind, parent)
    channels: tuple
    qc: QCReport
    columns: tuple                            # ColumnProfile, in table order


def _kind(value: Any) -> str:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int | np.integer):
        return "int"
    if isinstance(value, float | np.floating):
        return "float"
    if isinstance(value, str):
        return "text"
    return "json"


def _plain(value: Any) -> Any:
    """A JSON-safe value: numpy scalars to Python, mappings and sequences recursively."""
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset | np.ndarray):
        return [_plain(v) for v in value]
    return value


def _flat(meta: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in meta.items():
        if isinstance(value, Mapping):
            out.update({f"{key}.{sub}": v for sub, v in value.items()})
        else:
            out[key] = value
    return out


def _column_type(values: Sequence[Any]) -> str:
    kinds = {_kind(v) for v in values if v is not None}
    if kinds == {"int", "float"}:
        return "float"
    return kinds.pop() if len(kinds) == 1 else ("json" if kinds else "text")


def unit_table(loaded: LoadedDataset) -> UnitTable:
    """The loaded units (kept units, sorted by id) as a table."""
    metas = [_flat(r.meta) for r in loaded.records]
    keys = sorted({k for m in metas for k in m} - set(FIXED))
    columns = [Column("id", "text"), Column("group", "text"), Column("length", "int"),
               Column("anchor", "int")]
    for key in keys:
        columns.append(Column(key, _column_type([m.get(key) for m in metas])))
    rows = []
    for r, meta in zip(loaded.records, metas, strict=True):
        row: list[Any] = [r.id, r.group, int(r.length), int(r.anchor)]
        for col in columns[len(FIXED):]:
            v = meta.get(col.name)
            if v is not None and col.type == "json":
                v = _plain(v)
            elif v is not None and col.type == "float":
                v = float(v)
            elif isinstance(v, np.generic):
                v = v.item()
            row.append(v)
        rows.append(tuple(row))
    return UnitTable(columns=tuple(columns), rows=tuple(rows))


def _quantiles(x: np.ndarray) -> dict[str, float]:
    q = np.quantile(x, [0.0, 0.25, 0.5, 0.75, 1.0])
    return dict(zip(("min", "q1", "median", "q3", "max"), (float(v) for v in q), strict=True))


def _key(value: Any) -> str:
    return json.dumps(_plain(value), sort_keys=True)


def column_profile(col: Column, values: Sequence[Any]) -> ColumnProfile:
    present = [v for v in values if v is not None]
    counts = Counter(_key(v) for v in present)
    numeric = text_length = None
    if col.type in ("int", "float") and present:
        x = np.asarray(present, dtype=np.float64)
        x = x[~np.isnan(x)]
        numeric = _quantiles(x) if len(x) else None
    elif col.type == "text" and present:
        lengths = np.array([len(v) for v in present], dtype=np.float64)
        text_length = {"min": float(lengths.min()), "median": float(np.median(lengths)),
                       "max": float(lengths.max())}
    listed = None
    if len(counts) <= MAX_LEVELS:
        listed = tuple(sorted(((json.loads(k), n) for k, n in counts.items()),
                              key=lambda kv: (-kv[1], _key(kv[0]))))
    return ColumnProfile(name=col.name, type=col.type, n_missing=len(values) - len(present),
                         n_distinct=len(counts), numeric=numeric, text_length=text_length,
                         values=listed)


def profile(loaded: LoadedDataset) -> DatasetProfile:
    """Units, groups, replicates, channels, the load QC and a profile of every column."""
    table = unit_table(loaded)
    sizes = np.array(sorted(Counter(r.group for r in loaded.records).values()),
                     dtype=np.float64)
    per_group = ({"min": float(sizes.min()), "median": float(np.median(sizes)),
                  "max": float(sizes.max())} if len(sizes)
                 else {"min": math.nan, "median": math.nan, "max": math.nan})
    columns = tuple(column_profile(c, [row[k] for row in table.rows])
                    for k, c in enumerate(table.columns))
    return DatasetProfile(
        n_units=len(loaded.records), n_groups=len(sizes), units_per_group=per_group,
        replicates=tuple((r.id, r.kind, r.parent) for r in loaded.manifest.replicates),
        channels=tuple(loaded.channels), qc=qc.load_report(loaded), columns=columns)
