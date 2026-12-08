"""Data module, Layer 2: the adapter registry and the Ribo-seq adapter (AB, RB)."""
from __future__ import annotations

import math

import numpy as np
import pytest

import data_inputs as di
from core import nulls
from data import assemble, featurekit, manifest
from data.adapters import base, ribo
from data.contracts import ReaderError, UnknownAdapter
from data.features.presets import ribo as ribo_fs

# --- Layer 2: adapters.base --------------------------------------------------------------------


def test_ab01_ribo_is_registered():
    assert base.get("ribo") is ribo.ADAPTER
    assert "ribo" in base.known()
    assert isinstance(ribo.ADAPTER, base.Adapter)


def test_ab02_names_are_unique():
    with pytest.raises(ValueError, match="ribo"):
        base.register(ribo.RiboAdapter())


def test_ab03_unknown_adapter_lists_the_known():
    with pytest.raises(UnknownAdapter) as err:
        base.get("rna")
    assert "ribo" in str(err.value)


# --- Layer 2: adapters.ribo --------------------------------------------------------------------


@pytest.fixture
def tiny(tmp_path):
    """(manifest, params, raw) of TinyRibo."""
    m = manifest.load(di.tiny_ribo(str(tmp_path)))
    params = assemble.loader_params(ribo.ADAPTER, m)
    return m, params, ribo.read(m, params)


@pytest.fixture
def built(tmp_path):
    return assemble.build(manifest.load(di.tiny_ribo(str(tmp_path / "built"))))


def _unit(ds, name, k, kind="hypotheses"):
    return np.asarray(getattr(ds, kind)[name].values[k])


T1 = di.TINY_SEQUENCES["t1"]


def test_rb01_readers(tiny):
    m, _, raw = tiny
    assert ribo.read_fasta(m.annotation["sequences"].path)["t2"] == "CTGACCATGG"
    assert len(ribo.read_annotation(m.annotation["table"].path)) == 6


@pytest.mark.parametrize("rows, line, needle", [
    ("t1\t9\t1\nt1\t9\t2\n", 3, "repeated"),
    ("t1\t9\t-1\n", 2, "negative"),
    ("t1\t9.5\t1\n", 2, "not an integer"),
])
def test_rb02_read_counts_errors(tmp_path, rows, line, needle):
    path = tmp_path / "bad.tsv"
    path.write_text("transcript_id\tposition\tcount\n" + rows, encoding="utf-8")
    with pytest.raises(ReaderError) as err:
        ribo.read_counts(str(path))
    assert err.value.line == line and str(path) in str(err.value) and needle in str(err.value)
    assert f"line {line}" in str(err.value)


def test_rb02_missing_column(tmp_path):
    path = tmp_path / "bad.tsv"
    path.write_text("transcript_id\tposition\nt1\t9\n", encoding="utf-8")
    with pytest.raises(ReaderError, match="line 1: missing column 'count'"):
        ribo.read_counts(str(path))


def test_rb03_structure_positions_must_be_complete(tmp_path):
    rows = [f"t1\t{i}\t0\t0" for i in range(15) if i != 4]
    path = tmp_path / "s.tsv"
    path.write_text("transcript_id\tposition\tpaired\tlocal_dG\n" + "\n".join(rows) + "\n",
                    encoding="utf-8")
    with pytest.raises(ReaderError, match="not 0..n-1"):
        ribo.read_structure(str(path))


def test_rb04_units(tiny):
    _, params, raw = tiny
    records, drops = ribo.units(raw, params)
    assert [(r.id, r.group, r.length, r.anchor) for r in records] == [
        ("t1", "chr1", 12, 9), ("t2", "chr2", 9, 6), ("t6", "chr3", 7, 4)]
    assert [(d.unit_id, d.reason) for d in drops] == [
        ("t3", "SHORT_LEADER"), ("t4", "EXCLUDED_GROUP"), ("t5", "BAD_START")]


def test_rb05_cds_extension(tiny):
    _, params, raw = tiny
    params = {**params, "cds_extension": 3}
    records, drops = ribo.units(raw, params)
    assert [(r.id, r.length) for r in records] == [("t1", 15)]
    assert ("t2", "SEQ_TOO_SHORT") in [(d.unit_id, d.reason) for d in drops]
    assert ("t6", "SEQ_TOO_SHORT") in [(d.unit_id, d.reason) for d in drops]
    fs = ribo_fs.features(raw, records, {**params, **ribo_fs.PARAM_DEFAULTS})
    dist_aug = fs.covariates["dist_aug"]
    assert dist_aug.levels == 11
    assert (dist_aug.values[0][14], dist_aug.values[0][11]) == (0, 3)


def test_rb06_positional_and_nt1(built):
    ds = built.dataset
    for k, t in enumerate(("t1", "t2")):
        for name in ("dist_aug", "dist_5p"):
            np.testing.assert_array_equal(_unit(ds, name, k, "covariates"), di.EXPECTED[t][name])
        np.testing.assert_array_equal(_unit(ds, "nt1", k), di.EXPECTED[t]["nt1"])
    assert ds.covariates["dist_aug"].levels == 8 and ds.covariates["dist_5p"].levels == 6


def test_rb07_kmers():
    k3, k5 = ribo_fs.kmer(T1, 12, 3), ribo_fs.kmer(T1, 12, 5)
    assert (k3[0], k3[1], k3[11]) == (-1, 37, 58)
    assert (k5[1], k5[2]) == (-1, 595)


def test_rb08_sliding_window():
    sw = ribo_fs.sliding_window(T1, 12, 10)
    row = sw[0]
    assert sorted(row[row >= 0].tolist()) == [42, 45, 49, 52, 59, 62, 67, 68, 72, 76, 83]
    assert int((row == -1).sum()) == 10


def test_rb08_sw_levels(built):
    assert built.dataset.hypotheses["sw"].levels == 84
    assert built.dataset.hypotheses["sw"].kind == "MULTI_CATEGORICAL"


def test_rb09_start_context(built):
    ds = built.dataset
    for k, t in enumerate(("t1", "t2")):
        for name in ("start", "m3", "p4", "kozak"):
            np.testing.assert_array_equal(_unit(ds, name, k), di.EXPECTED[t][name], err_msg=name)


def test_rb10_uorfs(built):
    ds = built.dataset
    for k, t in enumerate(("t1", "t2")):
        for name in ("nuaug", "in_uorf"):
            np.testing.assert_array_equal(_unit(ds, name, k), di.EXPECTED[t][name], err_msg=name)
    _, _, geom = ribo_fs.uorf(T1, 9, 12)
    expected = np.zeros((12, 2))
    expected[1:6, 0] = math.log(2)
    np.testing.assert_array_equal(geom, expected)
    np.testing.assert_array_equal(ribo_fs.uorf(di.TINY_SEQUENCES["t2"].upper().replace("U", "T"),
                                            6, 9)[2], np.zeros((9, 2)))
    np.testing.assert_array_equal(_unit(ds, "uorf_geom", 0), expected)
    np.testing.assert_array_equal(_unit(ds, "uorf_geom", 1), np.zeros((9, 2)))


def test_rb11_structure_columns(tiny, built):
    _, _, raw = tiny
    paired, dg = ribo_fs.structure_columns(*raw.structure["t1"], 12)
    assert paired[0, 1] == pytest.approx(0.3, abs=1e-15)
    assert math.isnan(paired[10, 1])
    assert (dg[0, 1], dg[11, 1]) == (-12.0, -14.0)
    ds = built.dataset
    for name in ("paired", "dG"):
        v = np.concatenate(ds.hypotheses[name].values)
        np.testing.assert_allclose(v.mean(axis=0), 0.0, atol=1e-12)
        np.testing.assert_allclose(v.std(axis=0), 1.0, atol=1e-12)


def test_rb12_strata(built):
    ds = built.dataset
    for k, (t, gcq) in enumerate((("t1", 0), ("t2", 2))):
        np.testing.assert_array_equal(ds.strata["dist"][k], di.EXPECTED[t]["dist"])
        np.testing.assert_array_equal(ds.strata["dist_gc"][k],
                                      10 * np.array(di.EXPECTED[t]["dist"]) + gcq)
    groups = nulls.permutation_groups(ds, "dist")[0]
    assert [g.tolist() for g in groups] == [[10, 11], [8, 9], [6, 7], [0, 1], [2, 3], [4, 5]]


def test_rb13_catalog(built):
    names = [h.name for h in built.catalog]
    assert names == ["S1", "S3", "S5", "SW", "AUG", "UORF", "ST", "ST_paired", "ST_dG"]
    available = set(built.dataset.covariates) | set(built.dataset.hypotheses) | set(
        built.dataset.strata)
    without = ribo_fs.catalog({}, available - {"paired", "dG"})
    assert [h.name for h in without] == ["S1", "S3", "S5", "SW", "AUG", "UORF"]


def test_rb14_plants(built):
    ds = built.dataset
    plants = {h.name: h.plant for h in built.catalog}
    aug = plants["AUG"](ds, 0.5)
    assert list(aug) == ["start", "m3", "p4", "kozak"]
    for name, width in (("start", 10), ("m3", 4), ("p4", 4)):
        np.testing.assert_array_equal(aug[name], np.zeros(width))
    np.testing.assert_array_equal(aug["kozak"], [0.5, 0.0, -0.5])
    sw = plants["SW"](ds, 0.5)["sw"]
    effect = np.concatenate(featurekit.linear_effect(ds.hypotheses["sw"], sw))
    assert len(effect) == 21
    assert effect.std() == pytest.approx(0.5, abs=1e-12)
    np.testing.assert_allclose(sw.reshape(21, 4).sum(axis=1), 0.0, atol=1e-12)
    # Deterministic: the same plant twice.
    np.testing.assert_array_equal(plants["SW"](ds, 0.5)["sw"], sw)


def test_rb15_pattern_without_variation_is_zero(built):
    # Added (DS-05): a pattern plant whose log-rate is constant has no size; it is 0.
    from core.types import Feature
    constant = Feature(kind="CATEGORICAL", levels=3, values=[np.full(4, -1)])
    b = featurekit.pattern(constant, 0.5, np.random.default_rng(0))
    np.testing.assert_array_equal(b, np.zeros(3))
