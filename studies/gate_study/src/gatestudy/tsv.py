"""Tab-separated tables with a header row, sorted by their key columns, written byte-stably so
files compare byte for byte (SPEC 12.3)."""
from __future__ import annotations

import csv
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np


def fmt(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool | np.bool_):
        return "TRUE" if v else "FALSE"
    if isinstance(v, int | np.integer):
        return str(int(v))
    if isinstance(v, float | np.floating):
        v = float(v)
        if math.isnan(v):
            return "NaN"
        if math.isinf(v):
            return "Inf" if v > 0 else "-Inf"
        return repr(v)
    if isinstance(v, frozenset | set):
        return ",".join(sorted(str(x) for x in v))
    return str(v)


def _sort_key(row: Mapping[str, Any], keys: Sequence[str]) -> tuple:
    out = []
    for k in keys:
        v = row.get(k)
        if isinstance(v, bool | np.bool_):
            out.append((1, "", str(bool(v))))
        elif isinstance(v, int | float | np.integer | np.floating) and not (
                isinstance(v, float) and math.isnan(v)):
            out.append((0, float(v), ""))
        else:
            out.append((1, "", fmt(v)))
    return tuple(out)


def write(path: str | Path, rows: Sequence[Mapping[str, Any]], columns: Sequence[str],
          keys: Sequence[str]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    missing = {c for r in rows for c in columns if c not in r}
    if missing:
        raise KeyError(f"{path.name}: rows lack columns {sorted(missing)}")
    ordered = sorted(rows, key=lambda r: _sort_key(r, keys))
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write("\t".join(columns) + "\n")
        f.writelines("\t".join(fmt(r[c]) for c in columns) + "\n" for r in ordered)


def read(path: str | Path) -> list[dict[str, str]]:
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))


def num(s: str) -> float:
    if s in ("", "NaN"):
        return math.nan
    if s == "Inf":
        return math.inf
    if s == "-Inf":
        return -math.inf
    return float(s)


def flag(s: str) -> bool:
    if s not in ("TRUE", "FALSE"):
        raise ValueError(f"not a TSV boolean: {s!r}")
    return s == "TRUE"
