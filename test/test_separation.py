"""Separating loading, features and analysis policy (docs/DATA_SPEC_CHANGES.md, "Separation";
the spec's section 10.3, T-01 to T-17; T-18 and T-19 belong to phase 5).

Invariants: I-1 consumed units are masked or dropped, I-2 loading and exploration never read
outcomes, I-3 features never read outcomes, I-4 statistics fitted across units are fitted
after exclusion, I-6 only `materialize` builds a ReplicatedCounts, I-8 features fit the
adapter's unit contract.
"""
from __future__ import annotations

import csv
import json
import os
import re

import numpy as np
import pytest

import data_inputs as di
from core.types import InvalidSpec
from data import assemble, explore, learned, manifest, materialize, specs, store
from data.adapters import base, mpra, ribo, workflow
from data.adapters.utils.unitset import UnitSet, unit_ids64
from data.contracts import FeatureSelection, IncompatibleFeatures, ManifestError
from data.features import base as fbase
from data.features.presets import mpra as mpra_fs
from data.features.presets import ribo as ribo_fs
from data.features.presets import workflow as workflow_fs
from service import convert
from service import models as m

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")


def digests(fs_like) -> dict:
    """{name: digest} of every feature and every stratum of a dataset."""
    out = {f"cov:{n}": f.digest for n, f in fs_like.covariates.items()}
    out.update({f"hyp:{n}": f.digest for n, f in fs_like.hypotheses.items()})
    out.update({f"str:{n}": [np.asarray(a).tolist() for a in v]
                for n, v in fs_like.strata.items()})
    return out


def catalog_view(catalog) -> list:
    return [(h.name, tuple(h.components), h.stratum, tuple(h.extra_baseline), h.description)
            for h in catalog]


def records_view(loaded) -> list:
    return [(r.id, r.group, r.length, r.anchor, json.dumps(dict(r.meta), sort_keys=True,
                                                         default=str))
            for r in loaded.records]


# --- Phase 1: the protocols ------------------------------------------------------------------

def test_t01_adapters_load_and_presets_are_feature_specs():
    for adapter in (ribo.ADAPTER, mpra.ADAPTER, workflow.ADAPTER):
        assert not hasattr(adapter, "features") and not hasattr(adapter, "catalog")
        assert isinstance(adapter, base.Adapter)
        spec = fbase.default_for(adapter)
        assert isinstance(spec, fbase.FeatureSpec)
        assert spec.name == f"{adapter.name}.default" and spec.adapter == adapter.name
    assert {"ribo.default", "mpra_polysome.default", "workflow_runs.default"} <= set(
        fbase.known())


def test_t02_only_materialize_builds_a_replicated_counts():
    found = []
    for folder, _, files in os.walk(os.path.join(SRC, "data")):
        for name in files:
            if name.endswith(".py"):
                path = os.path.join(folder, name)
                with open(path, encoding="utf-8") as fh:
                    if re.search(r"\bReplicatedCounts\(", fh.read()):
                        found.append(os.path.relpath(path, SRC).replace(os.sep, "/"))
    assert found == ["data/materialize.py"]


def _permute_ribo_counts(folder: str) -> None:
    """Swap the counts between the positions of each transcript (the positions and every
    count stay; which position holds which count changes)."""
    gen = np.random.default_rng(0)
    for name in di.TINY_COUNTS:
        path = os.path.join(folder, name)
        with open(path, encoding="utf-8", newline="") as fh:
            rows = list(csv.reader(fh, delimiter="\t"))
        head, body = rows[0], rows[1:]
        by_unit: dict[str, list[int]] = {}
        for k, r in enumerate(body):
            by_unit.setdefault(r[0], []).append(k)
        for ks in by_unit.values():
            counts = [body[k][2] for k in ks]
            for k, c in zip(ks, gen.permutation(counts), strict=True):
                body[k][2] = str(c)
        with open(path, "w", encoding="utf-8", newline="") as fh:
            csv.writer(fh, delimiter="\t", lineterminator="\n").writerows([head, *body])


def _flip_outcomes(folder: str) -> None:
    """Flip every run's success (a failure gets the stage "flipped")."""
    path = os.path.join(folder, "runs.jsonl")
    with open(path, encoding="utf-8") as fh:
        runs = [json.loads(line) for line in fh if line.strip()]
    for r in runs:
        r["success"] = not r["success"]
        r.pop("stage", None)
        if not r["success"]:
            r["stage"] = "flipped"
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("".join(json.dumps(r) + "\n" for r in runs))


@pytest.fixture
def ribo_pair(tmp_path):
    a = manifest.load(di.tiny_ribo(str(tmp_path / "a")))
    path = di.tiny_ribo(str(tmp_path / "b"))
    _permute_ribo_counts(os.path.dirname(path))
    return a, manifest.load(path)


def _workflow_folder(tmp_path, name: str) -> str:
    folder = tmp_path / name
    folder.mkdir()
    with open(folder / "runs.jsonl", "w", encoding="utf-8", newline="\n") as fh:
        fh.write("".join(json.dumps(r) + "\n" for r in workflow.fixture_runs()))
    with open(folder / "manifest.toml", "w", encoding="utf-8", newline="\n") as fh:
        fh.write('[dataset]\nid = "wf"\nadapter = "workflow_runs"\n\n[[replicates]]\n'
                 'id = "runs"\nkind = "INDEPENDENT"\nfiles = [{ path = "runs.jsonl" }]\n')
    return str(folder)


@pytest.fixture
def workflow_pair(tmp_path):
    a = _workflow_folder(tmp_path, "a")
    b = _workflow_folder(tmp_path, "b")
    _flip_outcomes(b)
    return (manifest.load(os.path.join(a, "manifest.toml")),
            manifest.load(os.path.join(b, "manifest.toml")))


@pytest.mark.parametrize("pair", ["ribo_pair", "workflow_pair"])
def test_t03_cf09_the_unit_table_is_blind_to_outcomes(pair, request):
    a, b = request.getfixturevalue(pair)
    la, lb = assemble.load(a), assemble.load(b)
    assert records_view(la) == records_view(lb)
    assert explore.unit_table(la) == explore.unit_table(lb)


@pytest.mark.parametrize("pair", ["ribo_pair", "workflow_pair"])
def test_t04_cf10_features_strata_and_catalog_are_blind_to_outcomes(pair, request):
    a, b = (assemble.build(x) for x in request.getfixturevalue(pair))
    assert digests(a.dataset) == digests(b.dataset)
    assert catalog_view(a.catalog) == catalog_view(b.catalog)


def test_t05_unit_contract(monkeypatch):
    assert base.unit_contract(ribo.ADAPTER) == base.unit_contract(ribo.ADAPTER)
    assert base.unit_contract(ribo.ADAPTER) == "builtin:ribo:" + str(ribo.ADAPTER.version)
    before = base.unit_contract(ribo.ADAPTER)
    monkeypatch.setattr(ribo.ADAPTER, "version", "9.9.9")
    assert base.unit_contract(ribo.ADAPTER) != before


# --- Phase 2: selectable feature specs -------------------------------------------------------

def _ribo_manifest(tmp_path, name: str, params: str, features: str = "") -> manifest.Manifest:
    text = di.TINY_MANIFEST.replace("stratum_width = 2\n", params)
    if features:
        text = text.replace("[annotation]", features + "\n[annotation]")
    return manifest.load(di.tiny_ribo(str(tmp_path / name), manifest=text))


def test_t06_feature_params_route_from_either_table(tmp_path):
    legacy = _ribo_manifest(tmp_path, "a", "stratum_width = 2\nsw_half = 4\n")
    moved = _ribo_manifest(tmp_path, "b", "",
                           "[features.params]\nstratum_width = 2\nsw_half = 4\n")
    a, b = assemble.build(legacy), assemble.build(moved)
    assert digests(a.dataset) == digests(b.dataset)
    assert a.dataset.provenance["features"]["params"]["sw_half"] == 4
    codes = [w.code for w in convert.dataset_warnings(legacy, a)]
    assert codes.count("FEATURE_PARAM_IN_PARAMS") == 2
    assert "FEATURE_PARAM_IN_PARAMS" not in [w.code for w in convert.dataset_warnings(moved, b)]
    with pytest.raises(ManifestError, match=r"\[features.params\]: unknown parameter 'nope'"):
        assemble.build(_ribo_manifest(tmp_path, "c", "", "[features.params]\nnope = 1\n"))
    with pytest.raises(ManifestError, match=r"\[params\]: unknown parameter 'nope'"):
        assemble.build(_ribo_manifest(tmp_path, "d", "nope = 1\n"))
    with pytest.raises(ManifestError, match="the feature selection: unknown parameter 'x'"):
        assemble.build(legacy, FeatureSelection(params={"x": 1}))


def _sequence_set(adapter, ids, *, outcome_blind=False, name="disc_a", kmer="ATG",
                  contract=None):
    artifact = {"kind": "kmer_set", "schema": 1, "k": len(kmer), "kmers": [kmer],
                "mode": "presence"}
    units = UnitSet(unit_ids64(list(ids)))
    return learned.create(learned.document(
        adapter=adapter.name, unit_contract=contract or base.unit_contract(adapter),
        source={"dataset_id": "test", "manifest_fingerprint": None},
        discovery={"run_id": None, "module": {"name": "test", "version": "1.0.0"},
                   "params": {}, "scheme": {"type": "holdout"},
                   "outcome_blind": outcome_blind},
        scorer={"kind": "sequence", "field": "seq"}, exclusion="MASK", key="unit",
        n=len(units), consumed_sha256=learned.consumed_sha256("unit", units),
        features=[{"name": name, "artifact": artifact, "label": kmer, "status": "STRONG"}]),
        units)


@pytest.fixture
def mpra_manifest(tmp_path):
    return manifest.load(mpra.conformance_fixture(str(tmp_path / "mpra")))


def test_t07_features_of_another_adapter_or_contract_are_refused(tmp_path, mpra_manifest):
    tiny = manifest.load(di.tiny_ribo(str(tmp_path / "r")))
    with pytest.raises(IncompatibleFeatures, match="applies to adapter 'mpra_polysome'"):
        assemble.build(tiny, FeatureSelection(spec="mpra_polysome.default"))
    other = _sequence_set(mpra.ADAPTER, [], name="disc_other")
    with pytest.raises(IncompatibleFeatures, match="applies to adapter 'mpra_polysome'"):
        assemble.build(tiny, FeatureSelection(learned_sets=(other.id,)))
    stale = _sequence_set(mpra.ADAPTER, [], name="disc_stale", contract="builtin:mpra:0.0.1")
    with pytest.raises(IncompatibleFeatures, match="another unit contract"):
        assemble.build(mpra_manifest, FeatureSelection(learned_sets=(stale.id,)))


def test_t08_the_store_key_follows_the_selection(tmp_path, mpra_manifest):
    adapter = mpra.ADAPTER
    a = store.key(mpra_manifest, adapter)
    assert a == store.key(mpra_manifest, adapter, FeatureSelection())
    assert a != store.key(mpra_manifest, adapter, FeatureSelection(params={"nt_window": 3}))
    ls = _sequence_set(adapter, [], name="disc_key")
    assert a != store.key(mpra_manifest, adapter, FeatureSelection(learned_sets=(ls.id,)))
    cache = str(tmp_path / "cache")
    sel = FeatureSelection(params={"nt_window": 3})
    assert [store.cached_build(mpra_manifest, cache, sel)[1] for _ in range(2)] == [False, True]
    assert store.cached_build(mpra_manifest, cache)[1] is False


# --- Phase 3: learned sets and the exclusion ledger ------------------------------------------

def test_t09_mask_sets_consumed_units_missing(mpra_manifest):
    loaded = assemble.load(mpra_manifest)
    ids = [r.id for r in loaded.records]
    consumed = ids[::2]
    ls = _sequence_set(mpra.ADAPTER, consumed, name="disc_mask")
    b = assemble.build(mpra_manifest, FeatureSelection(learned_sets=(ls.id,)))
    feature = b.dataset.hypotheses["disc_mask"]
    missing = [bool(np.all(np.isnan(np.asarray(v, float)))) for v in feature.values]
    kept = [u.id for u in b.dataset.units]
    assert missing == [u in set(consumed) for u in kept]
    assert b.exclusions[ls.id] == {"masked": len(set(consumed) & set(kept)), "dropped": 0}
    assert "DISC_MASK" in [h.name for h in b.catalog]
    assert b.roles["disc_mask"] == frozenset({"covariate", "hypothesis"})
    blind = _sequence_set(mpra.ADAPTER, consumed, name="disc_blind", outcome_blind=True)
    b = assemble.build(mpra_manifest, FeatureSelection(learned_sets=(blind.id,)))
    assert not any(np.all(np.isnan(np.asarray(v, float)))
                   for v in b.dataset.hypotheses["disc_blind"].values)
    assert b.exclusions[blind.id]["masked"] == 0


def test_t11_a_set_masks_only_shared_consumed_units(mpra_manifest):
    """A set made on another dataset consumed some of these units and others it never saw."""
    ids = [r.id for r in assemble.load(mpra_manifest).records]
    consumed = [*ids[:3], "0123456789abcdef", "fedcba9876543210"]
    ls = _sequence_set(mpra.ADAPTER, consumed, name="disc_shared")
    b = assemble.build(mpra_manifest, FeatureSelection(learned_sets=(ls.id,)))
    assert b.exclusions[ls.id]["masked"] == len({u.id for u in b.dataset.units} & set(consumed))


@pytest.fixture
def workflow_learned(tmp_path):
    """(manifest path naming the fixture's learned set, the set)."""
    path = workflow.conformance_fixture(str(tmp_path / "wf"))
    with open(path, encoding="utf-8") as fh:
        set_id = re.search(r'learned_sets = \["(ls_[0-9a-f]+)"\]', fh.read()).group(1)
    return path, learned.load(set_id)


def test_t10_drop_reproduces_discovery_runs_also_for_later_runs(workflow_learned):
    path, ls = workflow_learned
    b = assemble.build(manifest.load(path))
    gone = {d.unit_id for d in b.qc.drops if d.reason == "USED_FOR_DISCOVERY"}
    cases = {u.split("/")[0] for u in gone}
    assert gone and cases == set(ls.consumed)
    assert b.qc.reads[("runs", "main")].dropped_unit == len(gone)
    assert b.exclusions[ls.id] == {"masked": 0, "dropped": len(gone)}
    # a run pulled later for a discovery case is dropped as well
    folder = os.path.dirname(path)
    with open(os.path.join(folder, "runs.jsonl"), encoding="utf-8") as fh:
        runs = [json.loads(line) for line in fh if line.strip()]
    late = next(r for r in runs if r["case"] in ls.consumed and r["version"] == "v1")
    runs.append({**late, "run": late["run"] + "-late"})
    with open(os.path.join(folder, "runs.jsonl"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("".join(json.dumps(r) + "\n" for r in runs))
    again = assemble.build(manifest.load(path))
    assert late["run"] + "-late" in {d.unit_id for d in again.qc.drops
                                     if d.reason == "USED_FOR_DISCOVERY"}


def test_t12_case_statistics_are_fitted_after_drop(workflow_learned):
    path, _ = workflow_learned
    b = assemble.build(manifest.load(path))
    loaded = assemble.load(manifest.load(path))
    kept = {u.id for u in b.dataset.units}
    pages = [r.meta["attributes"]["pages"] for r in loaded.records if r.id in kept]
    everything = [r.meta["attributes"]["pages"] for r in loaded.records]
    (name,) = [n for n in b.dataset.hypotheses if n.startswith("case.pages>")]
    threshold = float(name.split(">")[1])
    assert threshold == pytest.approx(float(np.median(pages)))
    assert np.median(pages) != np.median(everything) or len(pages) < len(everything)


def test_t13_learned_sets_are_content_addressed():
    a = _sequence_set(mpra.ADAPTER, ["u1", "u2"], name="disc_id")
    assert _sequence_set(mpra.ADAPTER, ["u1", "u2"], name="disc_id").id == a.id
    assert _sequence_set(mpra.ADAPTER, ["u1", "u2"], name="disc_id", kmer="ATC").id != a.id
    assert learned.ID.match(a.id)


def test_t13_a_modified_set_is_refused():
    a = _sequence_set(mpra.ADAPTER, ["u3"], name="disc_mod")
    path = os.path.join(learned.home(), a.id, learned.SET_FILE)
    with open(path, "rb") as fh:
        payload = fh.read()
    with open(path, "wb") as fh:
        fh.write(payload.replace(b'"ATG"', b'"ATC"'))
    with pytest.raises(learned.LearnedSetInvalid, match="modified"):
        learned.load(a.id)


def test_import_patterns_gives_the_learned_set_of_step_discovery(tmp_path):
    """`python -m data.learned import-patterns` converts a patterns file into the learned set
    step discovery writes today."""
    from data import stepdiscovery
    runs = workflow.fixture_runs()
    folder = tmp_path / "old"
    folder.mkdir()
    with open(folder / "runs.jsonl", "w", encoding="utf-8", newline="\n") as fh:
        fh.write("".join(json.dumps(r) + "\n" for r in runs))
    found = stepdiscovery.find(workflow.load_runs([(str(folder / "runs.jsonl"), "runs")]), (),
                               stepdiscovery.StepDiscoverySpec(seed=0, share=0.3,
                                                               min_support=2))
    found["patterns"] = found["patterns"] or [{
        "name": "step.step: [Tool]", "strand": "step", "module": "kmer_assoc", "score": 1.0,
        "support": 5, "aliases": [],
        "artifact": {"kind": "kmer_set", "schema": 1, "k": 1, "kmers": ["B"],
                     "mode": "presence"}}]
    with open(folder / "patterns.json", "w", encoding="utf-8") as fh:
        json.dump({"format": workflow.PATTERNS_FORMAT, **found}, fh)
    with open(folder / "manifest.toml", "w", encoding="utf-8", newline="\n") as fh:
        fh.write('[dataset]\nid = "old"\nadapter = "workflow_runs"\n\n[annotation]\n'
                 'patterns = "patterns.json"\n\n[[replicates]]\nid = "runs"\n'
                 'kind = "INDEPENDENT"\nfiles = [{ path = "runs.jsonl" }]\n')
    assert learned.main(["import-patterns", str(folder / "manifest.toml")]) == 0
    (ls,) = [s for s in learned.list_sets("workflow_runs")
             if s.data["discovery"].get("imported_from") == "patterns.json"]
    assert ls.names == [p["name"] for p in found["patterns"]]
    assert sorted(ls.consumed) == found["discovery_cases"]
    assert (ls.exclusion, ls.key) == ("DROP", "meta:case")


# --- Phase 4: roles, defaults, exploration ---------------------------------------------------

@pytest.fixture(scope="module")
def workflow_build(tmp_path_factory):
    return assemble.build(manifest.load(workflow.conformance_fixture(
        str(tmp_path_factory.mktemp("wfb")))))


def test_t15_roles(workflow_build):
    b = workflow_build
    defaults = materialize.build_defaults(b)
    (spec,) = specs.build(b.dataset, b.catalog, defaults, {"hypotheses": ["case.scanned"],
                                                           "baseline_covariates": []},
                          dict(b.roles))
    assert spec.hypotheses == ("case.scanned",) and spec.plants
    roles = {**b.roles, "case.scanned": frozenset({"covariate", "hypothesis"})}
    catalog = [h for h in b.catalog if h.name != "case.scanned"]
    (adhoc,) = specs.build(b.dataset, catalog, defaults, {"hypotheses": ["case.scanned"]},
                           roles)
    assert adhoc.hypotheses == ("case.scanned",) and "case.scanned" not in adhoc.plants
    with pytest.raises(InvalidSpec, match="hypothesis-capable"):
        specs.build(b.dataset, catalog, defaults, {"hypotheses": ["outcome"]}, dict(b.roles))
    only = {**b.roles, "case.scanned": frozenset({"hypothesis"})}
    with pytest.raises(InvalidSpec, match="case.scanned may not be a baseline covariate"):
        specs.build(b.dataset, b.catalog, defaults,
                    {"hypotheses": ["version"], "baseline_covariates": ["case.scanned"]}, only)
    with pytest.raises(InvalidSpec, match="baseline and a hypothesis component"):
        specs.build(b.dataset, b.catalog, defaults,
                    {"hypotheses": ["version"], "baseline_covariates": ["version"]},
                    dict(b.roles))


GOLDEN_DEFAULTS = {
    "ribo": {"baseline_covariates": ("dist_aug", "dist_5p"), "strata": "dist", "n_folds": 5,
             "bin_widths": (1, 5, 10, 20), "min_total": 10, "prior_sd": 1.0},
    "mpra_polysome": {"baseline_covariates": ("fraction",), "strata": None, "n_folds": 5,
                      "bin_widths": (1, 3), "min_total": 20, "prior_sd": 1.0},
    "workflow_runs": {"baseline_covariates": ("outcome",), "strata": None, "n_folds": 5,
                      "bin_widths": (1,), "min_total": 1, "evidence": "GROUPS",
                      "null": "UNITS", "multiplicity": "HOLM", "delta_star": 0.5},
}


def test_t16_defaults_have_owners():
    for adapter in (ribo.ADAPTER, mpra.ADAPTER, workflow.ADAPTER):
        assert set(adapter.analysis_defaults) <= base.ADAPTER_DEFAULT_KEYS
        spec = fbase.default_for(adapter)
        assert not set(spec.analysis_defaults) & base.ADAPTER_DEFAULT_KEYS
        assert materialize.defaults(adapter, spec) == GOLDEN_DEFAULTS[adapter.name]

    class Wrong(ribo.RiboAdapter):
        name = "wrong_defaults"
        analysis_defaults = {"strata": "dist"}  # noqa: RUF012

    with pytest.raises(ValueError, match="belong to feature specs"):
        base.register(Wrong())

    class WrongSpec(ribo_fs.RiboDefault):
        name, version = "wrong.spec", "1.0.0"
        analysis_defaults = {"n_folds": 3}  # noqa: RUF012

    with pytest.raises(ValueError, match="'n_folds' belongs to the adapter"):
        fbase.register(WrongSpec())


@pytest.mark.parametrize("pair", ["ribo_pair", "workflow_pair"])
def test_t17_exploration_is_blind_to_outcomes(pair, request):
    a, b = (assemble.load(x) for x in request.getfixturevalue(pair))
    pa, pb = explore.profile(a), explore.profile(b)
    assert pa.columns == pb.columns and (pa.n_units, pa.n_groups) == (pb.n_units, pb.n_groups)
    if pair == "workflow_pair":
        # a run's one read is its outcome; flipping it keeps every total. (Swapping ribo
        # counts between positions moves reads in and out of the window, so depth may change.)
        assert pa.qc.depth == pb.qc.depth
    view = convert.unit_page(explore.unit_table(a), 0, 1000, None)
    assert view == convert.unit_page(explore.unit_table(b), 0, 1000, None)


def test_t17_exploration_responses_hold_no_counts_or_outcomes(workflow_pair):
    loaded = assemble.load(workflow_pair[0])
    table = explore.unit_table(loaded)
    names = {c.name for c in table.columns}
    assert not names & {"success", "stage", "outcome", "counts"}
    assert set(m.DatasetProfile.model_fields) == {
        "n_units", "n_groups", "units_per_group", "replicates", "channels", "qc", "columns"}
    assert set(m.UnitPage.model_fields) == {"columns", "rows", "offset", "limit", "total"}
    profile = convert.dataset_profile(explore.profile(loaded), "wf")
    assert profile.n_units == len(loaded.records)


def test_features_preview_is_outcome_blind(workflow_pair):
    a, b = (assemble.build(x) for x in workflow_pair)
    pa = convert.features_preview(workflow_pair[0], a)
    pb = convert.features_preview(workflow_pair[1], b)
    assert pa.features == pb.features and pa.catalog == pb.catalog
    by_name = {f.name: f for f in pa.features}
    assert by_name["outcome"].allowed_roles == ["covariate"]
    assert by_name["version"].allowed_roles == ["covariate", "hypothesis"]


def test_presets_are_registered_with_their_params():
    for preset, keys in ((ribo_fs, {"stratum_width", "sw_half", "gc_half"}),
                         (mpra_fs, {"nt_window"}), (workflow_fs, {"max_levels"})):
        assert set(preset.PARAM_DEFAULTS) == keys
    assert not set(ribo.PARAM_DEFAULTS) & set(ribo_fs.PARAM_DEFAULTS)
