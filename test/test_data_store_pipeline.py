"""Data module, Layer 6: store and pipeline (ST, PI)."""
from __future__ import annotations

import json
import os

import pytest

import data_inputs as di
from data import assemble, export, manifest, pipeline, store
from data.adapters import ribo
from data.contracts import DataError
from data.features import base as fbase

TABLES = {"tasks", "verdicts", "transfer", "nulls", "dispersion", "resolution", "forecast",
          "power", "identifiability", "design", "qc_units", "qc_reads"}


@pytest.fixture
def tiny_path(tmp_path):
    return di.tiny_ribo(str(tmp_path / "tiny"))


# --- store -------------------------------------------------------------------------------------


def test_st01_save_and_load(tiny_path, tmp_path):
    m = manifest.load(tiny_path)
    b = assemble.build(m)
    key = store.key(m, ribo.ADAPTER)
    store.save(b, key, str(tmp_path / "cache"))
    back = store.load(key, str(tmp_path / "cache"))
    assert back.dataset.content_hash == b.dataset.content_hash
    assert back.qc == b.qc
    assert [h.name for h in back.catalog] == [h.name for h in b.catalog]
    assert back.adapter == b.adapter


def test_st02_second_build_is_a_hit(tiny_path, tmp_path, monkeypatch):
    calls = []
    real = assemble.build
    monkeypatch.setattr(assemble, "build", lambda m, sel=None: calls.append(1) or real(m, sel))
    m = manifest.load(tiny_path)
    first, hit1 = store.cached_build(m, str(tmp_path / "cache"))
    second, hit2 = store.cached_build(m, str(tmp_path / "cache"))
    assert (hit1, hit2) == (False, True) and len(calls) == 1
    assert second.dataset.content_hash == first.dataset.content_hash
    assert store.cached_build(m, None)[1] is False


def test_st03_changes_miss(tiny_path, tmp_path, monkeypatch):
    cache = str(tmp_path / "cache")
    store.cached_build(manifest.load(tiny_path), cache)
    r1 = os.path.join(os.path.dirname(tiny_path), "r1.tsv")
    with open(r1, "rb") as fh:
        data = fh.read()
    with open(r1, "wb") as fh:
        fh.write(data.replace(b"t3\t1\t7", b"t3\t1\t8"))
    m = manifest.load(tiny_path)
    assert store.cached_build(m, cache)[1] is False
    assert store.cached_build(m, cache)[1] is True
    monkeypatch.setattr(ribo.ADAPTER, "version", "9.9.9")
    # the default feature spec follows its loader (unit contract builtin:ribo:<version>)
    monkeypatch.setattr(fbase.get("ribo.default"), "unit_contract", "builtin:ribo:9.9.9")
    assert store.cached_build(m, cache)[1] is False


def test_st04_damaged_cache_is_a_miss(tiny_path, tmp_path):
    cache = str(tmp_path / "cache")
    m = manifest.load(tiny_path)
    built, _ = store.cached_build(m, cache)
    path = os.path.join(cache, store.key(m, ribo.ADAPTER), store.DATASET_FILE)
    with open(path, "rb") as fh:
        data = fh.read()
    with open(path, "wb") as fh:
        fh.write(data[: len(data) // 2])
    again, hit = store.cached_build(m, cache)
    assert hit is False
    assert again.dataset.content_hash == built.dataset.content_hash


# --- pipeline ----------------------------------------------------------------------------------


def test_pi01_tiny_ribo_run(tiny_path, tmp_path):
    out = str(tmp_path / "out")
    report = pipeline.run(tiny_path, out)
    assert set(os.listdir(out)) == {f"{t}.tsv" for t in TABLES} | {"run.json"}
    assert set(report.paths) == TABLES | {"run"}
    t = export.read(out)
    tasks = t["tasks"][1]
    assert len(tasks) == 18
    assert all(r[4] in ("RAN", "SKIPPED", "FAILED") for r in tasks)
    assert [r[2] for r in t["verdicts"][1]] == ["AUG", "SW"]
    assert t["identifiability"][1] == []
    assert [(r[2], r[3], r[5]) for r in tasks if r[2] == "T9"] == [
        ("T9", "AUG", "NO_MECHANISTIC_MODEL"), ("T9", "SW", "NO_MECHANISTIC_MODEL")]


def test_pi02_refuses_a_non_empty_folder(tiny_path, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "keep.txt").write_text("x")
    with pytest.raises(DataError, match="not empty"):
        pipeline.run(tiny_path, str(out))
    assert os.listdir(out) == ["keep.txt"]


def test_pi03_cached_rerun_is_identical(tiny_path, tmp_path):
    cache = str(tmp_path / "cache")
    a = pipeline.run(tiny_path, str(tmp_path / "a"), cache)
    b = pipeline.run(tiny_path, str(tmp_path / "b"), cache)
    assert (a.build_hit, b.build_hit) == (False, True)
    for name in TABLES:
        with open(a.paths[name], "rb") as fa, open(b.paths[name], "rb") as fb:
            assert fa.read() == fb.read(), name
    with open(b.paths["run"], encoding="utf-8") as fh:
        assert json.load(fh)["build_hit"] is True
    # overwrite replaces the tables
    c = pipeline.run(tiny_path, str(tmp_path / "a"), cache, overwrite=True)
    assert c.build_hit is True


def test_pi04_main(tiny_path, tmp_path, capsys):
    assert pipeline.main([tiny_path, "--out", str(tmp_path / "out")]) == 0
    assert "tasks.tsv" in capsys.readouterr().out
    bad = di.tiny_ribo(str(tmp_path / "bad"), manifest=di.TINY_MANIFEST.replace(
        'adapter = "ribo"', 'adapter = "rna"'))
    assert pipeline.main([bad, "--out", str(tmp_path / "out2")]) == 2
    err = capsys.readouterr().err
    assert "unknown adapter 'rna'" in err
