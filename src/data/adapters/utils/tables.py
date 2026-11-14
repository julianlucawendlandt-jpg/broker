"""Count tables: the wide and long readers and the alignment of file columns onto positions.

Shared by the MPRA adapter and stored adapters (docs/ADAPTER_BUILDER_SPEC_CHANGES.md, AB-05).
Files are CSV or TSV, gzipped when the name ends in ".gz"; blank lines are skipped. Every error
is a ReaderError naming the file and the 1-based line. The nouns in the messages ("unit",
"position") are the caller's, so an adapter reports in its own terms ("leader", "fraction").
"""
from __future__ import annotations

import csv
import gzip
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

import numpy as np

from ...contracts import ManifestError, ReaderError

DIGITS = "digits"                 # position columns: every column whose name is all digits
NORMALIZE = ("upper_t",)          # upper case, U as T


def normalize_key(text: str, normalize: str | None) -> str:
    """The unit key of a cell: stripped, then upper case with U as T for "upper_t"."""
    key = text.strip()
    return key.upper().replace("U", "T") if normalize == "upper_t" else key


def _rows(path: str, delimiter: str) -> Iterator[tuple[int, list[str]]]:
    """(line number, fields) of every line, the header first; blank lines skipped."""
    opener = gzip.open if path.endswith(".gz") else open
    try:
        with opener(path, "rt", encoding="utf-8", newline="") as fh:
            for n, row in enumerate(csv.reader(fh, delimiter=delimiter), start=1):
                if n == 1 or any(f.strip() for f in row):
                    yield n, row
    except (OSError, EOFError, UnicodeDecodeError, csv.Error) as err:
        raise ReaderError(path, None, f"cannot read: {err}") from None


def _numbers(path: str, lines: Sequence[int], rows: Sequence[Sequence[str]],
             width: int) -> np.ndarray:
    """The cells as one float row per line; ReaderError for the first cell that is not a
    number."""
    try:
        return np.array(rows, dtype=np.float64).reshape(len(rows), width)
    except ValueError:
        for n, row in zip(lines, rows, strict=True):
            for text in row:
                try:
                    float(text)
                except ValueError:
                    raise ReaderError(path, n, f"count {text!r} is not a number") from None
        raise


def _bad_counts(path: str, lines: Sequence[int], values: np.ndarray) -> ReaderError | None:
    """The error for the first row holding a non-integer or negative count, or None."""
    bad = ~np.isfinite(values) | (values != np.round(values)) | (values < 0)
    rows = np.flatnonzero(bad.reshape(len(values), -1).any(axis=1))
    if not len(rows):
        return None
    r = int(rows[0])
    row = values[r].reshape(-1)
    v = row[bad[r].reshape(-1)][0]
    problem = "is negative" if np.isfinite(v) and v == np.round(v) else "is not an integer"
    return ReaderError(path, lines[r], f"count {float(v):g} {problem}")


def _column(path: str, header: Sequence[str], name: str) -> int:
    if name not in header:
        raise ReaderError(path, 1, f"missing column {name!r}")
    return header.index(name)


def read_wide(path: str, *, unit_column: str, positions: str | Sequence[str] = DIGITS,
              delimiter: str = ",", normalize: str | None = None, unit_noun: str = "unit",
              position_noun: str = "position") -> tuple[tuple[str, ...], list[str], np.ndarray]:
    """(position labels, unit keys, counts: one int64 row per unit and one column per label).

    One row per unit. The position columns are those named by digits, in file order, or the
    listed columns in list order; every other column is ignored. ReaderError for a missing
    unit or listed column, no position column, a wrong number of fields, an empty or repeated
    unit and a count that is not a non-negative integer."""
    rows = _rows(path, delimiter)
    _, header = next(rows, (1, []))
    header = [c.strip() for c in header]
    col = _column(path, header, unit_column)
    if positions == DIGITS:
        columns = [k for k, c in enumerate(header) if c.isdigit()]
        if not columns:
            raise ReaderError(path, 1, f"no {position_noun} column (a column named by digits)")
    else:
        columns = [_column(path, header, name) for name in positions]
    lines: list[int] = []
    keys: list[str] = []
    cells: list[list[str]] = []
    seen: dict[str, int] = {}
    for n, row in rows:
        if len(row) != len(header):
            raise ReaderError(path, n, f"{len(row)} fields, the header has {len(header)}")
        key = normalize_key(row[col], normalize)
        if not key:
            raise ReaderError(path, n, f"empty {unit_noun}")
        if key in seen:
            raise ReaderError(path, n, f"{unit_noun} repeated from line {seen[key]}")
        seen[key] = n
        lines.append(n)
        keys.append(key)
        cells.append([row[k] for k in columns])
    values = _numbers(path, lines, cells, len(columns))
    bad = _bad_counts(path, lines, values)
    if bad is not None:
        raise bad
    return tuple(header[k] for k in columns), keys, values.astype(np.int64)


def read_long(path: str, *, unit_column: str, position_column: str, count_column: str,
              delimiter: str = ",", normalize: str | None = None,
              unit_noun: str = "unit") -> tuple[list[str], np.ndarray, np.ndarray]:
    """(unit keys, positions, counts), one entry per (unit, position) row. ReaderError for a
    missing column, a wrong number of fields, an empty unit, a position that is not an integer
    >= 0, a repeated (unit, position) pair and a count that is not a non-negative integer."""
    rows = _rows(path, delimiter)
    _, header = next(rows, (1, []))
    header = [c.strip() for c in header]
    cols = [_column(path, header, c) for c in (unit_column, position_column, count_column)]
    lines: list[int] = []
    keys: list[str] = []
    positions: list[int] = []
    counts: list[str] = []
    seen: dict[tuple[str, int], int] = {}
    for n, row in rows:
        if len(row) != len(header):
            raise ReaderError(path, n, f"{len(row)} fields, the header has {len(header)}")
        key = normalize_key(row[cols[0]], normalize)
        if not key:
            raise ReaderError(path, n, f"empty {unit_noun}")
        text = row[cols[1]].strip()
        if not text.isdigit():
            raise ReaderError(path, n, f"position {text!r} is not an integer >= 0")
        pair = (key, int(text))
        if pair in seen:
            raise ReaderError(path, n, f"{unit_noun} {key!r} at position {pair[1]} repeated "
                              f"from line {seen[pair]}")
        seen[pair] = n
        lines.append(n)
        keys.append(key)
        positions.append(pair[1])
        counts.append(row[cols[2]])
    values = _numbers(path, lines, [[c] for c in counts], 1)
    bad = _bad_counts(path, lines, values)
    if bad is not None:
        raise bad
    return keys, np.asarray(positions, dtype=np.int64), values[:, 0].astype(np.int64)


def read_annotation(path: str, *, key_column: str, fields: Sequence[str],
                    delimiter: str = ",", normalize: str | None = None,
                    unit_noun: str = "unit") -> dict[str, dict[str, str]]:
    """{unit key: {field: text}} of an annotation table, one row per unit. ReaderError for a
    missing column, a wrong number of fields, an empty or repeated key."""
    rows = _rows(path, delimiter)
    _, header = next(rows, (1, []))
    header = [c.strip() for c in header]
    key_col = _column(path, header, key_column)
    cols = {f: _column(path, header, f) for f in fields}
    out: dict[str, dict[str, str]] = {}
    seen: dict[str, int] = {}
    for n, row in rows:
        if len(row) != len(header):
            raise ReaderError(path, n, f"{len(row)} fields, the header has {len(header)}")
        key = normalize_key(row[key_col], normalize)
        if not key:
            raise ReaderError(path, n, f"empty {unit_noun}")
        if key in seen:
            raise ReaderError(path, n, f"{unit_noun} repeated from line {seen[key]}")
        seen[key] = n
        out[key] = {f: row[c].strip() for f, c in cols.items()}
    return out


# --- Aligning file columns onto positions ------------------------------------------------------

def check_position_map(fmap: Sequence[Any], n_replicates: int, param: str) -> list[str]:
    """Every problem of a position map (empty if none): one non-empty list of integers >= 0
    per replicate, or no lists at all."""
    problems = []
    if fmap and len(fmap) != n_replicates:
        problems.append(f"param {param} has {len(fmap)} lists for {n_replicates} replicates")
    for k, positions in enumerate(fmap):
        if not (isinstance(positions, list | tuple) and positions and all(
                isinstance(p, int) and not isinstance(p, bool) and p >= 0 for p in positions)):
            problems.append(f"param {param}[{k}] is not a non-empty list of integers >= 0")
    return problems


def file_positions(fmap: Sequence[Any], k: int, n_columns: int, path: str, param: str,
                   noun: str = "position") -> np.ndarray:
    """The position of every column of a file of the k-th replicate: fmap[k], or column j at
    position j for an empty map. ReaderError if fmap[k] has another length."""
    if not fmap:
        return np.arange(n_columns)
    positions = np.asarray(fmap[k], dtype=np.int64)
    if len(positions) != n_columns:
        raise ReaderError(path, 1, f"{n_columns} {noun} columns, {param}[{k}] has "
                          f"{len(positions)} entries")
    return positions


def align(counts: np.ndarray, positions: np.ndarray) -> np.ndarray:
    """The columns added into their positions: one column per position 0 .. max."""
    return counts @ np.eye(int(positions.max()) + 1, dtype=np.int64)[positions]


def check_widths(widths: Mapping[str, int], param: str | None) -> None:
    """ManifestError if the files (relpath -> number of positions) differ in width."""
    if len(set(widths.values())) > 1:
        hint = f"; set param {param}" if param else ""
        raise ManifestError(["the count files map onto different numbers of positions ("
                             + ", ".join(f"{p}: {n}" for p, n in widths.items()) + ")" + hint])
