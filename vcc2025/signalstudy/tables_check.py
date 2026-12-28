"""A TSV reader for the tests, typed the way the report writes.

`vcclib.tables.read_table` returns every cell as text, which is right for a pipeline that must
round-trip byte-identically and wrong for a test that wants to assert on a boolean or a float.
This converts the three rendered forms the report uses back into values, and lives beside the
report rather than in `vcclib` because it exists for the assertions and not for the pipeline.
"""
from __future__ import annotations

from pathlib import Path

from vcclib.tables import NAN, parse_float, read_table


def _value(text: str) -> object:
    if text in ("", NAN):
        return text
    if text in ("true", "false"):
        return text == "true"
    try:
        return parse_float(text)
    except ValueError:
        return text


def read_tsv(path: str | Path) -> list[dict[str, object]]:
    """The table's rows, each cell converted back from the text the writer rendered."""
    return [{k: _value(v) for k, v in row.items()} for row in read_table(path)]
