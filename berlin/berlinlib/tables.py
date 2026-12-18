"""Layer 1: read the delimited text files the Berlin sources publish.

Only the standard library is used (the project depends on numpy and scipy alone), so this
module carries the small amount of format handling the sources need: gzip and zip members,
Windows-1252 as well as UTF-8, semicolons as well as commas, and German decimal commas.

Rows are yielded one at a time; none of these readers holds a whole file in memory, which
matters for the 80 MB mission tables of use case 2.
"""
from __future__ import annotations

import contextlib
import csv
import gzip
import io
import zipfile
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path
from typing import IO, Any

from .errors import DataProblem

#: Encodings tried in order when a file's encoding is not known ("auto").
ENCODINGS = ("utf-8-sig", "cp1252")


@contextlib.contextmanager
def open_text(path: str | Path, encoding: str = "utf-8-sig",
              member: str | None = None) -> Iterator[IO[str]]:
    """A text handle on `path`, transparently un-gzipping `.gz` and opening a zip `member`.

    `encoding` may be "auto": the file is then decoded with the first of `ENCODINGS` that reads
    it without error (the Berlin sources are either UTF-8 or Windows-1252).
    """
    path = Path(path)
    if encoding == "auto":
        encoding = detect_encoding(path, member)
    if member is not None:
        with zipfile.ZipFile(path) as archive, archive.open(member) as raw:
            yield io.TextIOWrapper(raw, encoding=encoding, newline="")
        return
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding=encoding, newline="") as handle:
            yield handle
        return
    with path.open("r", encoding=encoding, newline="") as handle:
        yield handle


def detect_encoding(path: str | Path, member: str | None = None) -> str:
    """The first of `ENCODINGS` that decodes the start of the file; the last one as a
    fallback (cp1252 maps every byte, so it never fails)."""
    path = Path(path)
    if member is not None:
        with zipfile.ZipFile(path) as archive, archive.open(member) as raw:
            head = raw.read(1 << 16)
    elif path.suffix == ".gz":
        with gzip.open(path, "rb") as handle:
            head = handle.read(1 << 16)
    else:
        head = path.read_bytes()[: 1 << 16]
    for encoding in ENCODINGS:
        try:
            head.decode(encoding)
        except UnicodeDecodeError:
            continue
        return encoding
    return ENCODINGS[-1]


def zip_members(path: str | Path, suffix: str = "") -> list[str]:
    """The names in a zip archive, sorted, optionally only those ending in `suffix`."""
    with zipfile.ZipFile(path) as archive:
        return sorted(n for n in archive.namelist() if n.endswith(suffix))


def read_rows(path: str | Path, *, delimiter: str = ",", encoding: str = "utf-8-sig",
              member: str | None = None, required: Sequence[str] = (),
              skip: int = 0) -> Iterator[dict[str, str]]:
    """Every data row of a delimited file as {column: value}, columns stripped of whitespace.

    `required` names columns the file must have; a missing one raises DataProblem listing every
    one of them (so a changed source is reported once, not row by row). `skip` drops leading
    lines before the header, which the DWD station files need.
    """
    with open_text(path, encoding=encoding, member=member) as handle:
        for _ in range(skip):
            handle.readline()
        reader = csv.reader(handle, delimiter=delimiter)
        try:
            header = [name.strip() for name in next(reader)]
        except StopIteration:
            raise DataProblem([f"{path}: the file is empty"]) from None
        missing = [name for name in required if name not in header]
        if missing:
            raise DataProblem([f"{path}: no column {name!r} (found: {', '.join(header)})"
                               for name in missing])
        width = len(header)
        for values in reader:
            if not values or (len(values) == 1 and not values[0].strip()):
                continue
            if len(values) < width:
                values = [*values, *([""] * (width - len(values)))]
            yield {name: value.strip() for name, value in zip(header, values, strict=False)}


def to_int(value: str, default: int | None = None) -> int | None:
    """`value` as an int; `default` for an empty or unparsable field."""
    text = value.strip()
    if not text:
        return default
    try:
        return int(text)
    except ValueError:
        try:
            return int(float(text.replace(",", ".")))
        except ValueError:
            return default


def to_float(value: str, default: float | None = None) -> float | None:
    """`value` as a float, accepting a German decimal comma; `default` for an empty or
    unparsable field. DWD writes -999 for a missing measurement, which becomes `default`."""
    text = value.strip().replace(",", ".")
    if not text:
        return default
    try:
        number = float(text)
    except ValueError:
        return default
    return default if number <= -999.0 else number


def unique(values: Iterable[Any]) -> list[Any]:
    """The distinct values, in order of first appearance."""
    return list(dict.fromkeys(values))
