"""Determinism and idempotence: a single cell of any table must be reproducible alone."""
from __future__ import annotations

import math

import numpy as np
import pytest

from vcclib.errors import VccError
from vcclib.seeds import SeedPath
from vcclib.tables import append_rows, format_value, parse_float, read_table, write_table


def test_seed_path_round_trips() -> None:
    path = SeedPath.root(20251218).then(phase="phase1", pert="TMSB4X", rep=7, m=100)
    assert path.text == "phase1/pert=TMSB4X/rep=7/m=100"
    assert SeedPath.parse(20251218, path.text) == path


def test_seed_path_floats_round_trip() -> None:
    path = SeedPath.root(1).then(phase="g1", magnitude=0.25)
    assert SeedPath.parse(1, path.text) == path


def test_same_path_same_stream_different_path_different_stream() -> None:
    root = SeedPath.root(20251218)
    a = root.then(phase="p", pert="A").generator().random(5)
    again = root.then(phase="p", pert="A").generator().random(5)
    b = root.then(phase="p", pert="B").generator().random(5)
    assert np.array_equal(a, again)
    assert not np.array_equal(a, b)


def test_a_row_is_reproducible_from_its_seed_path_alone() -> None:
    """The property the spec asks for: a table's row names the stream that produced it."""
    recorded = SeedPath.root(20251218).then(phase="phase1", pert="C", rep=3, m=50)
    draw = recorded.generator().permutation(10)
    assert np.array_equal(SeedPath.parse(20251218, recorded.text).generator().permutation(10),
                          draw)


def test_format_value_is_stable() -> None:
    assert format_value(math.nan) == "NA"
    assert format_value(math.inf) == "inf"
    assert format_value(-math.inf) == "-inf"
    assert format_value(True) == "true"
    assert format_value(3) == "3"
    assert format_value(1e-5) == "1e-05"
    assert format_value(0.0) == "0"


def test_parse_float_inverts_format_value() -> None:
    """To the ten significant digits the writer promises, and no further.

    `PRECISION` is what makes two runs byte-identical; a value carrying more digits than that
    is rounded on the way out, deliberately, so the round-trip is exact only to that precision.
    """
    from vcclib.tables import PRECISION

    for value in (0.0, 1e-5, -2.25, 1234.5678901234, math.inf):
        assert parse_float(format_value(value)) == pytest.approx(
            value, rel=10.0 ** -(PRECISION - 1))
    assert math.isnan(parse_float(format_value(math.nan)))
    assert format_value(1234.5678901234) == "1234.56789"


def test_write_table_is_byte_identical_whatever_the_row_order(tmp_path) -> None:
    columns = ("b", "a", "value")
    rows = [{"b": "y", "a": "2", "value": 1.5}, {"b": "x", "a": "1", "value": 2.5}]
    first = write_table(tmp_path / "one.tsv", columns, rows).read_bytes()
    second = write_table(tmp_path / "two.tsv", columns, list(reversed(rows))).read_bytes()
    assert first == second, "completion order of a process pool must not leak into a file"


def test_write_table_rejects_an_undeclared_column(tmp_path) -> None:
    """A column nobody declared is a column nobody will read; the writer says so by name."""
    with pytest.raises(VccError, match="surprise"):
        write_table(tmp_path / "x.tsv", ("a",), [{"a": 1, "surprise": 2}])


def test_write_table_rejects_a_missing_column(tmp_path) -> None:
    with pytest.raises(VccError, match="b"):
        write_table(tmp_path / "x.tsv", ("a", "b"), [{"a": 1}])


def test_append_then_read_round_trips(tmp_path) -> None:
    path = tmp_path / "rows.tsv"
    columns = ("name", "value")
    append_rows(path, columns, [{"name": "A", "value": 1.0}])
    append_rows(path, columns, [{"name": "B", "value": 2.0}])
    rows = read_table(path)
    assert [r["name"] for r in rows] == ["A", "B"]
    assert parse_float(rows[1]["value"]) == 2.0
