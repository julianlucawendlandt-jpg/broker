"""Data module, Layer 3: assemble and the conformance suite (AS, CF / DA-05)."""
from __future__ import annotations

import dataclasses

import numpy as np
import pytest

import data_inputs as di
from core.types import InvalidDataset
from data import assemble, conformance, manifest
from data.adapters import base, mpra, ribo, workflow
from data.features import base as fbase
from data.features.presets import ribo as ribo_fs
from data.contracts import (ContractViolation, FeatureSet, HypothesisDef, ManifestError,
                            ReadAccount, UnitRecord)


@pytest.fixture
def tiny_manifest(tmp_path):
    return manifest.load(di.tiny_ribo(str(tmp_path)))


def test_as01_build(tiny_manifest):
    ds = assemble.build(tiny_manifest).dataset
    assert [(u.id, u.group, u.length, u.anchor) for u in ds.units] == [
        (t, di.EXPECTED[t]["group"], di.EXPECTED[t]["length"], di.EXPECTED[t]["anchor"])
        for t in ("t1", "t2")]
    for rep in ("R1", "R2"):
        for k, t in enumerate(("t1", "t2")):
            np.testing.assert_array_equal(ds.counts[(rep, "main")][k], di.EXPECTED[t][rep])
    assert set(ds.covariates) == {"dist_aug", "dist_5p"}
    assert set(ds.hypotheses) == {"nt1", "k3", "k5", "sw", "start", "m3", "p4", "kozak",
                                  "nuaug", "in_uorf", "uorf_geom", "paired", "dG"}
    assert set(ds.strata) == {"dist", "dist_gc"}
    assert ds.channels == ("main",)


def test_as02_drop_empty():
    records = [UnitRecord("a", "g", 2, 0), UnitRecord("b", "g", 2, 0), UnitRecord("c", "g", 2, 0)]
    arrays = {("R1", "main"): {"a": np.array([1, 0]), "b": np.zeros(2), "c": np.zeros(2)},
              ("P1", "main"): {"a": np.zeros(2), "b": np.array([0, 4]), "c": np.zeros(2)}}
    kept, out, drops = assemble.drop_empty(records, arrays, ["R1"])
    assert [r.id for r in kept] == ["a"]
    assert [(d.unit_id, d.reason) for d in drops] == [("b", "NO_READS"), ("c", "NO_READS")]
    assert set(out[("P1", "main")]) == {"a"}


def test_as02_pseudo_reads_of_a_dropped_unit_are_accounted(tmp_path):
    # Added (DS-03): t6's reads in a PSEUDO replicate do not keep it, and they move from
    # assigned to dropped_unit, so QC still balances.
    text = di.TINY_MANIFEST.replace(
        "[analysis]", '[[replicates]]\nid = "R1b"\nkind = "PSEUDO"\nparent = "R1"\n'
        'files = [{ path = "r1b.tsv" }]\n\n[analysis]')
    path = di.tiny_ribo(str(tmp_path), manifest=text)
    (tmp_path / "r1b.tsv").write_text("transcript_id\tposition\tcount\nt6\t2\t5\nt1\t9\t1\n",
                                      encoding="utf-8")
    b = assemble.build(manifest.load(path))
    assert [u.id for u in b.dataset.units] == ["t1", "t2"]
    assert b.qc.reads[("R1b", "main")] == ReadAccount(6, 1, 0, 0, 5)


def test_as03_resolve_params():
    with pytest.raises(ManifestError) as err:
        assemble.resolve_params(ribo.PARAM_DEFAULTS, {"min_leadr": 3, "pos_max": "5"})
    assert len(err.value.problems) == 2
    text = str(err.value)
    assert "min_leadr" in text and "pos_max" in text
    out = assemble.resolve_params(ribo.PARAM_DEFAULTS, {"exclude_groups": ["chrM"]})
    assert out["exclude_groups"] == ("chrM",) and out["pos_max"] == 300


class _StubSpec(ribo_fs.RiboDefault):
    """The ribo preset with its catalog or features replaced, the default of a stub adapter."""
    unit_contract = None

    def __init__(self, adapter, catalog=None, features=None):
        self.adapter, self.name = adapter, f"{adapter}.default"
        self._catalog, self._features = catalog, features

    def catalog(self, loader_params, params, available):
        return (self._catalog if self._catalog is not None
                else super().catalog(loader_params, params, available))

    def features(self, raw, records, loader_params, params):
        fs = super().features(raw, records, loader_params, params)
        return self._features(fs) if self._features else fs


def _with_adapter(monkeypatch, m, spec):
    """The manifest m read by a copy of the ribo adapter named spec.adapter, whose default
    feature spec is `spec`."""
    adapter = ribo.RiboAdapter()
    adapter.name = spec.adapter
    monkeypatch.setitem(base._REGISTRY, adapter.name, adapter)
    monkeypatch.setitem(fbase._DEFAULTS, adapter.name, spec)
    return dataclasses.replace(m, adapter=adapter.name)


def test_as04_catalog_with_a_missing_stratum(monkeypatch, tiny_manifest):
    stub = _StubSpec("stub_codon", catalog=[HypothesisDef("C", ("nt1",), stratum="codon")])
    with pytest.raises(ContractViolation, match="codon"):
        assemble.build(_with_adapter(monkeypatch, tiny_manifest, stub))


def test_as05_provenance(tiny_manifest):
    ds = assemble.build(tiny_manifest).dataset
    p = ds.provenance
    assert set(p) == assemble.PROVENANCE_KEYS
    assert len(p["files"]) == 6
    assert p["params"]["pos_max"] == 5 and "sw_half" not in p["params"]     # loader params
    assert p["features"]["name"] == "ribo.default" and p["features"]["params"]["sw_half"] == 10
    assert p["source"] == "data.ribo" and p["dataset_id"] == "tiny_ribo"
    assert p["manifest_fingerprint"] == tiny_manifest.fingerprint


def test_as06_invalid_dataset_passes_through(monkeypatch, tiny_manifest):
    from core.types import Feature

    def shorten(fs):
        bad = Feature(kind="BINARY", values=[np.zeros(3), np.zeros(9)])
        return FeatureSet(covariates=fs.covariates, hypotheses={**fs.hypotheses, "nt1": bad},
                          strata=fs.strata)

    stub = _StubSpec("stub_short", features=shorten)
    with pytest.raises(InvalidDataset):
        assemble.build(_with_adapter(monkeypatch, tiny_manifest, stub))


# --- Layer 3: conformance (DA-05: every registered adapter passes every check) ------------------

ADAPTER_MODULES = {"mpra_polysome": mpra, "ribo": ribo, "workflow_runs": workflow}


@pytest.mark.parametrize("check", sorted(conformance.CHECKS))
@pytest.mark.parametrize("adapter", base.builtins())
def test_da05_conformance(adapter, check, tmp_path):
    module = ADAPTER_MODULES[adapter]
    assert conformance.CHECKS[check](module.conformance_fixture, str(tmp_path)) == []
