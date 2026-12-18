"""Reading the file formats the Berlin sources publish, and caching what was downloaded."""
from __future__ import annotations

import gzip
import json
import zipfile
from pathlib import Path

import pytest

from berlinlib import tables
from berlinlib.cache import Cache, looks_like_html
from berlinlib.errors import DataProblem, SourceUnavailable


def write(path: Path, text: str, encoding: str = "utf-8") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode(encoding))
    return path


class TestReadRows:
    def test_comma_separated_utf8(self, tmp_path: Path) -> None:
        path = write(tmp_path / "a.csv", "a,b\n1,Neukölln\n2,Mitte\n")
        rows = list(tables.read_rows(path))
        assert rows == [{"a": "1", "b": "Neukölln"}, {"a": "2", "b": "Mitte"}]

    def test_semicolon_separated_windows_1252(self, tmp_path: Path) -> None:
        path = write(tmp_path / "b.csv", "LOR;ORT\n01100308;Neukölln\n", encoding="cp1252")
        rows = list(tables.read_rows(path, delimiter=";", encoding="auto"))
        assert rows == [{"LOR": "01100308", "ORT": "Neukölln"}]

    def test_gzip_is_transparent(self, tmp_path: Path) -> None:
        path = tmp_path / "c.csv.gz"
        with gzip.open(path, "wt", encoding="utf-8") as handle:
            handle.write("x,y\n1,2\n")
        assert list(tables.read_rows(path)) == [{"x": "1", "y": "2"}]

    def test_a_zip_member_is_read(self, tmp_path: Path) -> None:
        path = tmp_path / "d.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("produkt_x.txt", "A;B\n1;2\n")
            archive.writestr("Metadaten.txt", "ignored")
        assert tables.zip_members(path, ".txt") == ["Metadaten.txt", "produkt_x.txt"]
        rows = list(tables.read_rows(path, delimiter=";", member="produkt_x.txt"))
        assert rows == [{"A": "1", "B": "2"}]

    def test_leading_lines_can_be_skipped(self, tmp_path: Path) -> None:
        path = write(tmp_path / "e.csv", "junk\nmore junk\na,b\n1,2\n")
        assert list(tables.read_rows(path, skip=2)) == [{"a": "1", "b": "2"}]

    def test_a_short_row_is_padded(self, tmp_path: Path) -> None:
        path = write(tmp_path / "f.csv", "a,b,c\n1,2\n")
        assert list(tables.read_rows(path)) == [{"a": "1", "b": "2", "c": ""}]

    def test_blank_lines_are_skipped(self, tmp_path: Path) -> None:
        path = write(tmp_path / "g.csv", "a\n1\n\n2\n")
        assert list(tables.read_rows(path)) == [{"a": "1"}, {"a": "2"}]

    def test_a_missing_column_names_every_missing_one(self, tmp_path: Path) -> None:
        path = write(tmp_path / "h.csv", "a,b\n1,2\n")
        with pytest.raises(DataProblem) as err:
            list(tables.read_rows(path, required=["a", "x", "y"]))
        assert len(err.value.problems) == 2
        assert "'x'" in err.value.problems[0]

    def test_an_empty_file_is_reported(self, tmp_path: Path) -> None:
        path = write(tmp_path / "i.csv", "")
        with pytest.raises(DataProblem, match="empty"):
            list(tables.read_rows(path))


class TestNumbers:
    @pytest.mark.parametrize(("text", "expected"), [
        ("5", 5), ("  7 ", 7), ("", None), ("x", None), ("3.9", 3),
    ])
    def test_to_int(self, text: str, expected: int | None) -> None:
        assert tables.to_int(text) == expected

    @pytest.mark.parametrize(("text", "expected"), [
        ("1.5", 1.5), ("1,5", 1.5), ("", None), ("-999", None), ("-999.0", None), ("x", None),
        ("0", 0.0),
    ])
    def test_to_float_treats_the_dwd_missing_code_as_absent(self, text: str,
                                                            expected: float | None) -> None:
        assert tables.to_float(text) == expected

    def test_unique_keeps_the_first_appearance(self) -> None:
        assert tables.unique(["b", "a", "b", "c", "a"]) == ["b", "a", "c"]


class TestCache:
    def test_html_is_recognised(self) -> None:
        assert looks_like_html(b"<!doctype html>\n<html>")
        assert looks_like_html(b"\xef\xbb\xbf  <HTML>")
        assert not looks_like_html(b"a,b\n1,2\n")
        assert not looks_like_html(b"PK\x03\x04")

    def test_a_manually_placed_file_is_adopted_with_its_hash(self, cache: Cache) -> None:
        cache.root.mkdir(parents=True)
        (cache.root / "manual.csv").write_bytes(b"a,b\n1,2\n")
        entry = cache.adopt("manual.csv", "https://example.invalid/manual.csv")
        assert entry.manual and entry.bytes == 8
        assert len(entry.sha256) == 64
        assert [f.name for f in cache.manifest()] == ["manual.csv"]

    def test_adopting_a_missing_file_says_what_to_do(self, cache: Cache) -> None:
        with pytest.raises(SourceUnavailable) as err:
            cache.adopt("absent.csv", "https://example.invalid/absent.csv")
        assert err.value.expected_name == "absent.csv"
        assert "download it by hand" in str(err.value)

    def test_the_manifest_survives_a_new_cache_object(self, cache: Cache) -> None:
        cache.root.mkdir(parents=True)
        (cache.root / "x.csv").write_text("a\n1\n", encoding="utf-8")
        cache.adopt("x.csv")
        again = Cache(cache.root)
        assert [f.name for f in again.manifest()] == ["x.csv"]
        assert json.loads(again.manifest_path.read_text(encoding="utf-8"))["x.csv"]["manual"]

    def test_local_reports_an_absent_or_empty_file(self, cache: Cache) -> None:
        assert cache.local("nothing.csv") is None
        cache.root.mkdir(parents=True)
        (cache.root / "empty.csv").write_bytes(b"")
        assert cache.local("empty.csv") is None

    def test_an_unreachable_url_names_the_source_and_the_remedy(self, cache: Cache) -> None:
        with pytest.raises(SourceUnavailable) as err:
            cache.fetch("http://127.0.0.1:9/nothing.csv", "nothing.csv", expect="csv")
        assert err.value.url == "http://127.0.0.1:9/nothing.csv"
        assert err.value.expected_name == "nothing.csv"
