"""Data module acceptance tests (DA-01 to DA-04; DA-05 is in test_data_assemble.py), and the
TinyRibo version of the core test CR2-02."""
from __future__ import annotations

import importlib.util
import json
import os
import sys

import numpy as np
import pytest

import data_inputs as di
from core import models
from data import assemble, manifest, materialize, pipeline, specs, store
from data.adapters import ribo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def tiny_run(tmp_path):
    path = di.tiny_ribo(str(tmp_path / "tiny"))
    cache, out = str(tmp_path / "cache"), str(tmp_path / "out")
    report = pipeline.run(path, out, cache)
    m = manifest.load(path)
    cached = store.load(store.key(m, ribo.ADAPTER), cache)
    return m, report, cached, out


def test_da01_cached_dataset_and_qc_files(tiny_run):
    m, report, cached, out = tiny_run
    ds = cached.dataset
    assert [u.id for u in ds.units] == ["t1", "t2"]
    for k, t in enumerate(("t1", "t2")):
        e = di.EXPECTED[t]
        u = ds.units[k]
        assert (u.group, u.length, u.anchor) == (e["group"], e["length"], e["anchor"])
        for rep in ("R1", "R2"):
            np.testing.assert_array_equal(ds.counts[(rep, "main")][k], e[rep])
        for name in ("dist_aug", "dist_5p"):
            np.testing.assert_array_equal(ds.covariates[name].values[k], e[name])
        for name in ("nt1", "start", "m3", "p4", "kozak", "nuaug", "in_uorf"):
            np.testing.assert_array_equal(ds.hypotheses[name].values[k], e[name], err_msg=name)
        np.testing.assert_array_equal(ds.strata["dist"][k], e["dist"])
    with open(os.path.join(out, "qc_reads.tsv"), encoding="utf-8") as fh:
        assert fh.read() == (
            "dataset\treplicate\tchannel\ttotal\tassigned\tout_of_window\tunknown_unit\t"
            "dropped_unit\tmedian_reads\tmean_reads\n"
            "tiny_ribo\tR1\tmain\t22\t10\t5\t0\t7\t5.0\t5.0\n"
            "tiny_ribo\tR2\tmain\t17\t8\t0\t9\t0\t4.0\t4.0\n")
    with open(os.path.join(out, "qc_units.tsv"), encoding="utf-8") as fh:
        assert fh.read() == ("dataset\tunit_id\treason\n" + "".join(
            f"tiny_ribo\t{u}\t{r}\n" for u, r in di.EXPECTED_DROPS))


def test_da02_provenance_chain(tiny_run):
    m, report, cached, out = tiny_run
    with open(report.paths["run"], encoding="utf-8") as fh:
        record = json.load(fh)
    ds_hash = cached.dataset.content_hash
    assert record["dataset_hash"] == ds_hash
    assert record["results"] and all(p["dataset"] == ds_hash
                                     for p in record["results"].values())
    assert cached.dataset.provenance["manifest_fingerprint"] == m.fingerprint
    assert record["manifest_fingerprint"] == m.fingerprint
    built = specs.build(cached.dataset, cached.catalog, materialize.build_defaults(cached), m.analysis)
    assert list(report.spec_ids) == [s.content_hash[:12] for s in built]
    assert sorted(record["specs"]) == sorted(report.spec_ids)
    assert all(record["results"][specs.spec_id(s)]["spec"] == s.content_hash for s in built)


def test_cr2_02_tiny_ribo_bundle_blocks(tiny_run):
    # The TinyRibo version of CR2-02 (docs/SPEC_CHANGES.md, SC-08): bundle AUG, no covariates.
    ds = tiny_run[2].dataset
    dm = models.design_matrix(ds, ["t1", "t2"], [], ["start", "m3", "p4", "kozak"])
    assert {k: (v.start, v.stop) for k, v in dm.blocks.items()} == {
        "start": (0, 10), "m3": (10, 14), "p4": (14, 18), "kozak": (18, 21)}
    X = dm.X.toarray()
    assert set(np.flatnonzero(X[12 + 6])) == {0, 10, 16, 18}
    assert set(np.flatnonzero(X[12 + 0])) == {2}


# --- DA-03: parity with the legacy FeatureTable --------------------------------------------------


def _legacy(monkeypatch):
    """(toy_panel, simulate, base_eta, FeatureTable, position_strata) from the legacy code."""
    monkeypatch.syspath_prepend(ROOT)
    from src.analysis.recoverability.features import FeatureTable
    from src.analysis.recoverability.tests.test_likelihood import base_eta, simulate, toy_panel
    path = os.path.join(ROOT, "src", "analysis", "recoverability", "04_shuffle_nulls.py")
    spec = importlib.util.spec_from_file_location("legacy_shuffle_nulls", path)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "legacy_shuffle_nulls", module)
    spec.loader.exec_module(module)
    return toy_panel, simulate, base_eta, FeatureTable, module.position_strata


def test_da03_legacy_parity(monkeypatch, tmp_path):
    toy_panel, simulate, base_eta, FeatureTable, position_strata = _legacy(monkeypatch)
    panel = toy_panel(50, seed=0)
    ft = FeatureTable(panel)
    gen = np.random.default_rng(1)
    for rep in ("rep1", "rep2"):
        simulate(ft, panel, base_eta(ft), 200, gen, rep)
    b = assemble.build(manifest.load(di.legacy_panel(str(tmp_path), panel, ("rep1", "rep2"))))
    ds = b.dataset
    assert len(ds.units) == len(panel)
    strata = position_strata(ft)
    q = np.quantile(ft.gc, [0.2, 0.4, 0.6, 0.8])
    gc_strata = strata * 10 + np.searchsorted(q, ft.gc)
    for t, rec in enumerate(panel):
        k = ds.unit_index[rec["transcript_id"]]
        lo, hi = ft.tx_start[t], ft.tx_start[t + 1]
        assert ds.units[k].length == ft.n_eval[t]
        for rep in ("rep1", "rep2"):
            np.testing.assert_array_equal(ds.counts[(rep, "main")][k],
                                          ft.counts(panel, rep)[lo:hi])
        for name in ("nt1", "k3", "k5", "start", "m3", "p4", "kozak", "nuaug"):
            np.testing.assert_array_equal(ds.hypotheses[name].values[k],
                                          ft.cat[name][lo:hi, 0], err_msg=name)
        np.testing.assert_array_equal(ds.hypotheses["in_uorf"].values[k],
                                      (ft.cat["in_uorf"][lo:hi, 0] == 0).astype(int))
        ours, theirs = ds.hypotheses["sw"].values[k], ft.cat["sw"][lo:hi]
        assert all(sorted(a[a >= 0].tolist()) == sorted(b_[b_ >= 0].tolist())
                   for a, b_ in zip(ours, theirs, strict=True))
        for name in ("uorf_geom", "paired", "dG"):
            np.testing.assert_allclose(ds.hypotheses[name].values[k], ft.cont[name][lo:hi],
                                       rtol=0, atol=1e-12, err_msg=name)
        np.testing.assert_array_equal(ds.strata["dist"][k], strata[lo:hi])
        np.testing.assert_array_equal(ds.strata["dist_gc"][k], gc_strata[lo:hi])


# --- DA-04: a planted Kozak effect is recovered, independent structure is not --------------------


@pytest.mark.slow
def test_da04_planted_ribo(tmp_path):
    analysis = ('hypotheses = ["AUG", "ST"]\nn_perm = 19\nn_sim = 20\nn_boot = 50\n'
                'bin_widths = [1]\ndepth_fractions = [1.0]\n')
    path = di.planted_ribo(str(tmp_path / "planted"), U=400, depth=200, seed=0,
                           analysis=analysis)
    pipeline.run(path, str(tmp_path / "out"))
    from data import export
    verdicts = {r[2]: r[3] for r in export.read(str(tmp_path / "out"))["verdicts"][1]}
    assert verdicts["AUG"] == "RECOVERABLE", verdicts
    assert verdicts["ST"] != "RECOVERABLE", verdicts
