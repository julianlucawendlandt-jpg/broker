"""Layer 1: write and read the analysis's row data as TSV, byte-identically.

Idempotence is a requirement of this analysis: a re-run with the same manifest must produce
byte-identical outputs. Two things in a naive CSV writer break that, and both are fixed here:

* **Float formatting.** `str(x)` is shortest-round-trip and therefore stable, but it renders
  1e-5 as "1e-05" on one platform and "1e-005" on another, and it writes "nan"/"inf" in a form
  no reader agrees on. Values go out through `format_value`, which is fixed-precision and
  explicit about the non-finite cases.
* **Row order.** Results arrive from a process pool in completion order. `write_table` sorts
  rows by the columns named in `sort_by` before writing, so the file does not record the order
  the machine happened to finish in.

Columns are declared, not inferred: a row missing a declared column is an error, and a row
carrying an undeclared one is an error too. A silently dropped column is the kind of mistake
that is only noticed three phases later.
"""
from __future__ import annotations

import csv
import math
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from .errors import DataContractError

#: Digits of precision for floats. Ten is comfortably below float64's 17-digit round trip, so
#: two runs that differ only in the last bits of an accumulation still write the same file,
#: and comfortably above anything this analysis reports.
PRECISION = 10

#: How the three non-finite float values are written and read back.
NAN, POS_INF, NEG_INF = "NA", "inf", "-inf"


def format_value(value: Any) -> str:
    """One cell, rendered so that the same value always produces the same bytes."""
    if value is None:
        return NAN
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float | int) and not isinstance(value, bool):
        number = float(value)
        if math.isnan(number):
            return NAN
        if math.isinf(number):
            return POS_INF if number > 0 else NEG_INF
        if isinstance(value, int):
            return str(value)
        text = f"{number:.{PRECISION}g}"
        return "0" if text in ("-0", "-0.0") else text
    text = str(value)
    if "\t" in text or "\n" in text or "\r" in text:
        raise DataContractError([f"a cell contains a tab or newline: {text!r}"])
    return text


def parse_float(text: str) -> float:
    """A cell written by `format_value` read back as a float."""
    stripped = text.strip()
    if stripped in ("", NAN):
        return math.nan
    return float(stripped)


def write_table(path: str | Path, columns: Sequence[str], rows: Iterable[Mapping[str, Any]],
                sort_by: Sequence[str] | None = None) -> Path:
    """Write `rows` to `path` as TSV with exactly `columns`, in that order.

    `sort_by` names columns to sort by (as rendered text, so the order is stable and does not
    depend on a mixed-type comparison); it defaults to every column, which makes the file a
    deterministic function of the set of rows. Writing goes to a temporary file in the same
    directory and is then moved into place, so an interrupted run never leaves a half-written
    table behind.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    keys = tuple(columns if sort_by is None else sort_by)
    rendered = [_render_row(row, columns) for row in rows]
    missing = [k for k in keys if k not in columns]
    if missing:
        raise DataContractError([f"sort_by names a column the table does not have: {k}"
                                 for k in missing])
    rendered.sort(key=lambda row: tuple(row[k] for k in keys))
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n",
                            quoting=csv.QUOTE_NONE, escapechar=None)
        writer.writerow(columns)
        for row in rendered:
            writer.writerow([row[c] for c in columns])
    tmp.replace(path)
    return path


def append_rows(path: str | Path, columns: Sequence[str],
                rows: Iterable[Mapping[str, Any]]) -> Path:
    """Append `rows` to `path`, writing the header first if the file does not exist.

    Used only by the checkpoint shards, which are per-perturbation and therefore written by
    one process each; the merged tables go through `write_table` and are sorted.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    exists = path.exists()
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n",
                            quoting=csv.QUOTE_NONE, escapechar=None)
        if not exists:
            writer.writerow(columns)
        for row in rows:
            rendered = _render_row(row, columns)
            writer.writerow([rendered[c] for c in columns])
    return path


def read_table(path: str | Path) -> list[dict[str, str]]:
    """Every row of a TSV written here, as {column: text}. Values stay text; a caller that
    wants numbers calls `parse_float`, which knows how non-finite values were written."""
    with Path(path).open("r", encoding="utf-8", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle, delimiter="\t")]


def _render_row(row: Mapping[str, Any], columns: Sequence[str]) -> dict[str, str]:
    """`row` as rendered text, checked against `columns`."""
    extra = sorted(set(row) - set(columns))
    missing = sorted(set(columns) - set(row))
    if extra or missing:
        raise DataContractError(
            [f"row has an undeclared column {name!r}" for name in extra]
            + [f"row is missing the column {name!r}" for name in missing])
    return {name: format_value(row[name]) for name in columns}
