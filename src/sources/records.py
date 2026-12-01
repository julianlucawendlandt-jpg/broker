"""Canonical JSON and JSON Lines.

`canonical_json(x)` = json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=False):
every hash and every JSON Lines record a connector writes uses it, unless the connector states
otherwise. `merge_keyed` is the append mode of the REST connector.
"""
from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any, BinaryIO

from . import jsonptr


def canonical_json(x: Any) -> str:
    return json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def jsonl_line(record: Any) -> bytes:
    """One JSON Lines line: canonical JSON, UTF-8, ending in "\\n"."""
    return (canonical_json(record) + "\n").encode("utf-8")


def write_jsonl(path: str, records: Iterable[Any]) -> int:
    """Write the records as canonical JSON Lines; how many."""
    n = 0
    with open(path, "wb") as fh:
        for record in records:
            fh.write(jsonl_line(record))
            n += 1
    return n


def read_jsonl(fh: BinaryIO) -> list[Any]:
    """The records of a JSON Lines file; blank lines are skipped."""
    return [json.loads(line) for line in fh if line.strip()]


def record_key(record: Any, pointer: str) -> str:
    """The key of a record: the string or integer (not a bool) the pointer refers to, as
    canonical JSON, so "1" and 1 differ. ValueError for a missing key or one of another type."""
    value = jsonptr.resolve(record, pointer, None)
    if isinstance(value, bool) or not isinstance(value, str | int):
        found = "nothing" if value is None else canonical_json(value)
        raise ValueError(f"a record has no string or integer key at {pointer!r} (found {found})")
    return canonical_json(value)


def merge_keyed(parent: BinaryIO | None, records: Iterable[Any], pointer: str,
                out: BinaryIO) -> dict[str, int]:
    """Copy the parent's lines byte for byte, then append the records whose key was not seen,
    in their order; within the records the first occurrence wins, and a record keeps the
    version it had when it was first pulled. Counts: kept (the parent's lines), added,
    duplicates."""
    seen: set[str] = set()
    kept = added = duplicates = 0
    if parent is not None:
        for line in parent:
            if not line.strip():
                continue
            seen.add(record_key(json.loads(line), pointer))
            out.write(line if line.endswith(b"\n") else line + b"\n")
            kept += 1
    for record in records:
        key = record_key(record, pointer)
        if key in seen:
            duplicates += 1
            continue
        seen.add(key)
        out.write(jsonl_line(record))
        added += 1
    return {"kept": kept, "added": added, "duplicates": duplicates}
