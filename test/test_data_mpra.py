"""Data module, Layer 2: the polysome MPRA adapter (MP). Added with the adapter
(docs/DATA_SPEC_CHANGES.md, DS-18). The conformance checks run in test_data_assemble.py."""
from __future__ import annotations

import gzip
import importlib.util

import numpy as np
import pytest

from data import assemble, featurekit, manifest
from data.adapters import base, mpra
from data.contracts import ManifestError, ReaderError
from data.features.presets import mpra as mpra_fs

LEADERS = mpra.FIXTURE_LEADERS


@pytest.fixture
def fixture_path(tmp_path):
    return mpra.conformance_fixture(str(tmp_path / "mpra"))


@pytest.fixture
def built(fixture_path):
    return assemble.build(manifest.load(fixture_path))


def _write(path, text):
    path.write_text(text, encoding="utf-8")
    return str(path)


def _rewrite_manifest(path: str, old: str, new: str) -> str:
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    assert old in text
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text.replace(old, new))
    return path


def test_mp01_registered():
    assert base.get("mpra_polysome") is mpra.ADAPTER
    assert isinstance(mpra.ADAPTER, base.Adapter)


def test_mp02_read_table_plain_and_gzipped(tmp_path):
    text = ",utr,00,01,total,rl\n0,acgu,2.0,0.0,2.0,0.0\n\n1,GGCC,1,3,4,0.75\n"
    plain = _write(tmp_path / "a.csv", text)
    packed = str(tmp_path / "a.csv.gz")
    with gzip.open(packed, "wt", encoding="utf-8", newline="") as fh:
        fh.write(text)
    for path in (plain, packed):
        labels, leaders, counts = mpra.read_table(path)
        assert labels == ("00", "01")
        assert leaders == ["ACGT", "GGCC"]
        assert counts.dtype == np.int64
        np.testing.assert_array_equal(counts, [[2, 0], [1, 3]])


@pytest.mark.parametrize("text, line, needle", [
    ("x,00\nA,1\n", 1, "missing column 'utr'"),
    ("utr,total\nA,1\n", 1, "no fraction column"),
    ("utr,00\nA,1,2\n", 2, "3 fields"),
    ("utr,00\n,1\n", 2, "empty leader"),
    ("utr,00\nA,1\nC,1\na,2\n", 4, "repeated from line 2"),
    ("utr,00\nA,1\nC,1.5\n", 3, "1.5 is not an integer"),
    ("utr,00\nA,-2\n", 2, "is negative"),
    ("utr,00\nA,x\n", 2, "'x' is not a number"),
])
def test_mp03_read_table_errors(tmp_path, text, line, needle):
    path = _write(tmp_path / "bad.csv", text)
    with pytest.raises(ReaderError) as err:
        mpra.read_table(path)
    assert err.value.line == line and needle in str(err.value)


def test_mp04_fraction_map_aligns_and_adds(fixture_path, built):
    # R1 has 00..03 with 02 and 03 added into position 2; R2 has 01..03 (fixture docstring).
    m = manifest.load(fixture_path)
    params = assemble.loader_params(mpra.ADAPTER, m)
    tables = mpra.count_tables_of(m, params)
    _, _, r1 = mpra.read_table(m.replicates[0].files[0].path)
    np.testing.assert_array_equal(tables[0].counts, np.c_[r1[:, :2], r1[:, 2] + r1[:, 3]])
    assert [t.counts.shape[1] for t in tables] == [3, 3]
    ds = built.dataset
    assert {u.length for u in ds.units} == {3} and {u.anchor for u in ds.units} == {0}
    for acc in built.qc.reads.values():
        assert acc.is_conserved and acc.out_of_window == 0 and acc.unknown_unit == 0


def test_mp05_fraction_map_problems(fixture_path):
    _rewrite_manifest(fixture_path, "fraction_map = [[0, 1, 2, 2], [0, 1, 2]]",
                      "fraction_map = [[0, 1, 2, 2]]")
    with pytest.raises(ManifestError, match="1 lists for 2 replicates"):
        assemble.build(manifest.load(fixture_path))
    _rewrite_manifest(fixture_path, "fraction_map = [[0, 1, 2, 2]]",
                      "fraction_map = [[0, 1, 2], [0, 1, 2]]")
    with pytest.raises(ReaderError, match=r"4 fraction columns, fraction_map\[0\] has 3"):
        assemble.build(manifest.load(fixture_path))
    _rewrite_manifest(fixture_path, "fraction_map = [[0, 1, 2], [0, 1, 2]]", "")
    with pytest.raises(ManifestError, match="different numbers of positions"):
        assemble.build(manifest.load(fixture_path))


def test_mp06_param_problems_are_all_listed(fixture_path):
    _rewrite_manifest(fixture_path, "min_reads = 5",
                      'min_reads = -1\nstructure = "rnafold"\nmax_units = -3')
    _rewrite_manifest(fixture_path, "n_groups = 4", "n_groups = 0")
    with pytest.raises(ManifestError) as err:
        assemble.build(manifest.load(fixture_path))
    text = str(err.value)
    for needle in ("structure 'rnafold'", "min_reads = -1", "max_units = -3", "n_groups = 0"):
        assert needle in text


def test_mp07_units_and_drops(built):
    ds = built.dataset
    by_reason = {d.reason: d.unit_id for d in built.qc.drops}
    assert by_reason == {"MISSING_REPLICATE": mpra.leader_id(LEADERS[8]),
                         "LOW_READS": mpra.leader_id(LEADERS[9])}
    assert [u.id for u in ds.units] == sorted(mpra.leader_id(s) for s in LEADERS[:8])
    assert all(len(u.id) == 16 for u in ds.units)
    assert {u.group for u in ds.units} <= {"g0", "g1", "g2", "g3"}
    # Reads of dropped leaders are accounted as dropped_unit.
    assert built.qc.reads[("R1", "main")].dropped_unit == 60
    assert built.qc.reads[("R2", "main")].dropped_unit == 2


def test_mp08_subsampling_is_by_sequence_hash(fixture_path):
    _rewrite_manifest(fixture_path, "min_reads = 5", "min_reads = 5\nmax_units = 3")
    b = assemble.build(manifest.load(fixture_path))
    kept = sorted(LEADERS[:8], key=lambda s: mpra.leader_hash("sample", s))[:3]
    assert [u.id for u in b.dataset.units] == sorted(mpra.leader_id(s) for s in kept)
    assert sum(d.reason == "SUBSAMPLED" for d in b.qc.drops) == 5


def test_mp09_orf_classes():
    cls = {s: {k for k, v in mpra_fs.orf_classes(s).items() if v} for s in LEADERS[:4]}
    assert cls == {LEADERS[0]: {"uaug", "uorf"}, LEADERS[1]: set(),
                   LEADERS[2]: {"uaug", "uaug_oof"}, LEADERS[3]: {"uaug", "uaug_if"}}
    # The frame is counted against the CDS start right after the leader.
    assert mpra_fs.orf_classes("ATGCC")["uaug_oof"] and mpra_fs.orf_classes("ATGCCC")["uaug_if"]
    assert mpra_fs.orf_classes("ATGTAA")["uorf"] and not mpra_fs.orf_classes("ATGCTAA")["uorf"]


def test_mp10_crossed_coding(built):
    ds = built.dataset
    P = 3
    k = ds.unit_index[mpra.leader_id(LEADERS[0])]
    none = ds.unit_index[mpra.leader_id(LEADERS[1])]
    f = ds.hypotheses["uorf"]
    assert f.kind == "CATEGORICAL" and f.levels == P
    np.testing.assert_array_equal(f.values[k], [0, 1, 2])
    np.testing.assert_array_equal(f.values[none], [-1, -1, -1])
    np.testing.assert_array_equal(ds.covariates["fraction"].values[k], [0, 1, 2])
    koz = ds.hypotheses["kozak"]
    assert koz.kind == "MULTI_CATEGORICAL" and koz.levels == 4 * mpra_fs.KOZAK_WINDOW * P
    codes = mpra_fs.window_codes(LEADERS[0], mpra_fs.KOZAK_WINDOW)     # ...CACCA
    np.testing.assert_array_equal(codes, [1, 4, 9, 13, 16])
    np.testing.assert_array_equal(koz.values[k], codes[None, :] * P + np.arange(P)[:, None])
    np.testing.assert_array_equal(mpra_fs.window_codes("AN", 3), [-1, 4, -1])
    assert ds.hypotheses["nt"].levels == 4 * 4 * P             # nt_window = 4
    gc = ds.hypotheses["gc"]
    assert gc.kind == "CONTINUOUS" and gc.n_columns == P
    z = np.array([v[0, 0] for v in gc.values])
    assert z.mean() == pytest.approx(0.0, abs=1e-12) and z.std() == pytest.approx(1.0)
    np.testing.assert_array_equal(gc.values[k], z[k] * np.eye(P))
    assert "mfe" not in ds.hypotheses and ds.strata == {}


def test_mp11_shuffled_keeps_the_prevalence(built):
    ds = built.dataset

    def carriers(name):
        return np.array([v[0] >= 0 for v in ds.hypotheses[name].values])

    assert carriers("shuffled").sum() == carriers("uaug").sum()


def test_mp12_catalog_and_plants(built):
    ds = built.dataset
    names = [h.name for h in built.catalog]
    assert names == [n for n, _, _ in mpra_fs.CATALOG if n != "STRUCTURE"]
    assert all(h.stratum is None and h.extra_baseline == () for h in built.catalog)
    plants = {h.name: h.plant for h in built.catalog}
    for name, comp in (("UORF", "uorf"), ("KOZAK", "kozak"), ("GC", "gc")):
        b = plants[name](ds, 0.5)[comp]
        effect = np.concatenate(featurekit.linear_effect(ds.feature(comp), b))
        assert effect.std() == pytest.approx(0.5, abs=1e-12)
        np.testing.assert_array_equal(plants[name](ds, 0.5)[comp], b)
    b = plants["UORF"](ds, 0.5)["uorf"]
    assert b[0] < b[1] < b[2]                                # towards heavier fractions
    koz = plants["KOZAK"](ds, 0.5)["kozak"].reshape(mpra_fs.KOZAK_WINDOW, 4, 3)
    np.testing.assert_allclose(koz.sum(axis=1), 0.0, atol=1e-12)


@pytest.mark.skipif(importlib.util.find_spec("RNA") is None, reason="ViennaRNA not installed")
def test_mp13_structure_from_vienna(fixture_path):
    _rewrite_manifest(fixture_path, "min_reads = 5", 'min_reads = 5\nstructure = "vienna"')
    b = assemble.build(manifest.load(fixture_path))
    assert "STRUCTURE" in [h.name for h in b.catalog]
    assert b.dataset.hypotheses["mfe"].n_columns == 3
    assert mpra_fs.mfe("GGGGAAAACCCC") < 0
    assert mpra_fs.mfe("AAAAAAAAAA") == 0

