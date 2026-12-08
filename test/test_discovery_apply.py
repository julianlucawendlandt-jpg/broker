"""Learned sets of discovery runs (LS-01 .. LS-04); the checks V-10 .. V-16, CF-08 and CF-09
(VD-01 .. VD-09) and learned features in the loader (LD-01 .. LD-05) of spec_version 1 adapters
with applied discovery; discovery spec sections 5.4, 7.5 and 8, deviations in
docs/DISCOVERY_SPEC_CHANGES.md. Applying a run to a draft is gone (separation spec 8.4): the v1
drafts here are written by the test helper `legacy_discovery`."""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import sys

import legacy_discovery as legacy
import numpy as np
import pytest
from discovery_draft import NAME, VERSION, make_demo, make_draft

from data import assemble, learned, manifest
from data import discovery_runs as D
from data.adapters import base
from data.adapters.build import publish, validate
from data.adapters.load.adapter import SpecAdapter
from data.adapters.utils import discovered
from data.adapters.utils import spec as s
from data.adapters.utils.definition import read_definition
from data.adapters.utils.discovery import Candidate, CandidateSet, DiscoveryError
from data.adapters.utils.errors import SpecError
from data.adapters.utils.learned import SEQ_TOO_SHORT, USED_FOR_DISCOVERY
from data.adapters.utils.unitset import UnitSet, unit_ids64
from data.discovery.testing import FIXED_SET, FixedDiscoveryModule, kmer_candidate

SCHEME = D.SchemeRequest(type="adaptive", seed=7, cap=0.5, schedule=(0.25,),
                         strength=D.StrengthSpec(b=5))
KEYS = sorted(c.canonical_key for c in FIXED_SET.candidates)    # equal strength: key order


def run(demo, found=FIXED_SET, seed=7) -> str:
    module = FixedDiscoveryModule([found])
    request = D.DiscoveryRequest(module=module.info.name, params={},
                                 scheme=dataclasses.replace(SCHEME, seed=seed))
    return demo.run(module, request, min_subsample_units=10).run_id


def text_of(drafts, draft_id) -> str:
    return drafts.read_file(draft_id, "adapter.yaml")


def owned(drafts, draft_id) -> tuple[list[str], list[str]]:
    spec = s.check(text_of(drafts, draft_id))
    return ([f.name for f in spec.features if f.origin is not None],
            [c.name for c in spec.catalog if c.origin is not None])


def codes(drafts, draft_id) -> set[str]:
    return {p.split(":")[0] for p in drafts.get(draft_id).problems}


@pytest.fixture
def demo(tmp_path):
    return make_demo(str(tmp_path / "demo"))


@pytest.fixture
def applied(tmp_path, demo):
    drafts, did = make_draft(str(tmp_path / "home"))
    run_id = run(demo)
    legacy.apply(drafts, did, run_id, demo.root, D.AllStrong())
    return drafts, did, run_id, demo


# --- LS: learned sets of a run (separation spec 6.4) -------------------------------------------

def test_ls01_a_learned_set_holds_the_selection(demo):
    run_id = run(demo)
    found = demo.learned_set(run_id, D.AllStrong())
    assert [f["canonical_key"] for f in found.features] == KEYS
    assert [f["name"] for f in found.features] == [
        "disc_kmer_atgat", "disc_kmer_ctgac", "disc_kmer_gcgcg"]
    assert (found.exclusion, found.key, found.scorer["kind"], found.scorer["field"]) == (
        "MASK", "unit", "sequence", "seq")
    assert found.adapter == {"name": NAME, "unit_contract": base.unit_contract(demo.adapter)}
    assert found.data["discovery"]["run_id"] == run_id
    assert found.data["discovery"]["selection"] == {"keys": KEYS, "include_weak": False}
    units = D.read_run(run_id, demo.root)[2]
    assert found.data["consumption"]["sha256"] == hashlib.sha256(units).hexdigest()


def test_ls02_the_same_selection_gives_the_same_set(demo):
    run_id = run(demo)
    first = demo.learned_set(run_id, D.TopN(2))
    again = demo.learned_set(run_id, D.Keys(tuple(KEYS[:2])))
    other = demo.learned_set(run_id, D.TopN(1))
    assert first.id == again.id != other.id
    assert learned.load(first.id, demo.learned_root).features == first.features


def test_ls03_unknown_runs_keys_and_prefixes_are_refused(demo):
    run_id = run(demo)
    for args, code in (((run_id, D.Keys(("kmer:NOPE",))), "CANDIDATE_UNKNOWN"),
                       (("r_000000000000", D.AllStrong()), "RUN_NOT_FOUND"),
                       ((run_id, D.AllStrong(), "Bad prefix"), "PARAMS_INVALID")):
        with pytest.raises(DiscoveryError) as err:
            demo.learned_set(*args)
        assert err.value.code == code


def test_ls04_unknown_dropped_or_weak_keys_are_refused(demo):
    weak = run(demo, CandidateSet((kmer_candidate("CTGAC"),)), seed=9)
    with open(os.path.join(D.runs_dir(demo.root), weak, D.CANDIDATES_FILE),
              encoding="utf-8") as fh:
        found = json.load(fh)
    found["candidates"][0]["status"] = "WEAK"
    for selection in (D.Keys(("kmer:NOPE",)), D.TopN(1)):
        with pytest.raises(DiscoveryError) as err:
            D.select(found["candidates"], found["dropped"], selection)
        assert err.value.code == "CANDIDATE_UNKNOWN"
    assert D.select(found["candidates"], [], D.TopN(1, include_weak=True)) == (
        ["kmer:CTGAC"], True)


def test_feature_names_slug_keys_and_number_collisions():
    """Discovery modules spec IA-5: prefix + slug, at most 63 characters, collisions _2, _3."""
    keys = ["kmer:CTGAC@start[0,50]#presence", "kmer:ctgac@start[0,50]#presence",
            "KMER:CTGAC@START[0,50]#PRESENCE", "gpair:ACG>TTA[0,30]%3=0@all#presence",
            "x" * 128, "x" * 127 + "y"]
    names = D.feature_names(keys, "disc_")
    assert list(names.values()) == [
        "disc_kmer_ctgac_start_0_50_presence", "disc_kmer_ctgac_start_0_50_presence_2",
        "disc_kmer_ctgac_start_0_50_presence_3", "disc_gpair_acg_tta_0_30_3_0_all_presence",
        "disc_" + "x" * 58, "disc_" + "x" * 56 + "_2"]
    assert all(re.fullmatch(r"[a-z][a-z0-9_]{0,62}", n) for n in names.values())


# --- A spec_version 1 draft with applied discovery ---------------------------------------------

def test_ap01_the_legacy_draft_is_valid(applied):
    drafts, did, run_id, _ = applied
    names = ["disc_kmer_atgat", "disc_kmer_ctgac", "disc_kmer_gcgcg"]
    assert owned(drafts, did) == (names, [n.upper() for n in names])
    block = s.check(text_of(drafts, did)).discovery
    assert (block["run"], list(block["applied"]["keys"])) == (run_id, KEYS)
    assert drafts.get(did).problems == ()
    assert drafts.get(did).discovery == {"run": run_id, "applied_keys": KEYS, "stale": False}


def test_file_api_refuses_learned_paths(applied):
    drafts, did, _, _ = applied
    with pytest.raises(DiscoveryError) as err:
        drafts.write_file(did, "learned/disc_kmer_ctgac.json", "{}")
    assert err.value.code == "FILE_OWNED_BY_DISCOVERY"


# --- VD: V-10 .. V-16 --------------------------------------------------------------------------

def _rewrite(path: str, change) -> None:
    with open(path, "rb") as fh:
        data = fh.read()
    with open(path, "wb") as fh:
        fh.write(change(data))


def _learned(name: str):
    return lambda drafts, did, run_id: os.path.join(drafts.path(did), "learned", name)


def _yaml(old: str, new: str):
    def edit(drafts, did, run_id):
        text = text_of(drafts, did)
        assert old in text
        drafts.write_file(did, "adapter.yaml", text.replace(old, new, 1))
    return edit


def _file(where, change):
    return lambda drafts, did, run_id: _rewrite(where(drafts, did, run_id), change)


def _blind(data: bytes) -> bytes:
    return data.replace(b'"outcome_blind": false', b'"outcome_blind": true')


def _units(drafts, did, run_id):
    return os.path.join(drafts.path(did), "learned", "_runs", run_id, "units.u64")


@pytest.mark.parametrize("mutate, code", [
    (_file(_learned("disc_kmer_ctgac.json"), lambda d: d[:-3]), "LEARNED_FILE_INVALID"),
    (lambda dr, did, r: os.remove(_learned("disc_kmer_atgat.json")(dr, did, r)),
     "LEARNED_REF_INVALID"),
    (_yaml("key: kmer:CTGAC\n      status: STRONG", "key: kmer:CTGAC\n      status: WEAK"),
     "LEARNED_RUN_INCONSISTENT"),
    (_yaml("default: 1\n", "default: 2\n"), "STALE_DISCOVERY"),
    (_yaml("doc: k-mer CTGAC (discovered, STRONG)", "doc: my own words"),
     "DISCOVERED_ENTRY_MODIFIED"),
    (_yaml("    seed: 7\n", "    seed: 8\n"), "DISCOVERED_ENTRY_MODIFIED"),
    (_file(_learned("disc_kmer_gcgcg.json"), _blind), "OUTCOME_BLIND_INVALID"),
    (_yaml("    type: adaptive\n", "    type: insample\n"), "INSAMPLE_FORBIDDEN"),
    (_file(_units, lambda d: bytes([d[0] ^ 1]) + d[1:]), "UNITS_FILE_MISMATCH"),
], ids=["V-10", "V-11", "V-12", "V-13", "V-14-entry", "V-14-block", "V-15-blind",
        "V-15-insample", "V-16"])
def test_vd01_07_checks_find_each_break(applied, mutate, code):
    drafts, did, run_id, _ = applied
    mutate(drafts, did, run_id)
    assert code in codes(drafts, did), drafts.get(did).problems


def test_vd_publish_refuses_a_broken_discovery(applied, tmp_path):
    drafts, did, _, _ = applied
    _yaml("doc: k-mer CTGAC (discovered, STRONG)", "doc: my own words")(drafts, did, None)
    with pytest.raises(SpecError, match="DISCOVERED_ENTRY_MODIFIED"):
        publish.publish(drafts.path(did), str(tmp_path / "store"), NAME, VERSION)


def _pwm(key: str, start: int) -> Candidate:
    """A PWM in the window start .. start + 6: no value for leaders shorter than start + 4."""
    return Candidate(canonical_key=key, label=key, score=0.0, support=0, artifact={
        "kind": "pwm", "schema": 1, "alphabet": "ACGT", "aggregate": "max",
        "log_odds": np.eye(4).tolist(), "window": {"anchor": "start", "start": start,
                                                   "end": start + 6}})


def test_vd08_09_ld03_conformance_and_warnings_of_learned_features(tmp_path, demo):
    """CF-08 passes; a fixture without a value for a learned feature warns FIXTURE_ALL_DROPPED
    (CF-09), one with most units without a value LEARNED_FEATURE_SPARSE (LD-03)."""
    drafts, did = make_draft(str(tmp_path / "home"), fixture_lengths=(20, 30))
    found = CandidateSet((kmer_candidate("CTGAC"), _pwm("pwm:late", 24), _pwm("pwm:never", 30)))
    legacy.apply(drafts, did, run(demo, found), demo.root, D.AllStrong())
    result = validate.validate(drafts.path(did), name=NAME, version=VERSION)
    assert result.ok, (result.errors, result.conformance)
    assert [c.passed for c in result.conformance if c.check == "CF-08"] == [True]
    warned = {(w.code, w.feature) for w in result.warnings}
    assert {("LEARNED_FEATURE_SPARSE", "disc_pwm_late"),
            ("FIXTURE_ALL_DROPPED", "disc_pwm_never")} <= warned
    dropped = {f.name: dict(f.dropped) for f in result.dataset.features}
    assert dropped["disc_pwm_never"] == {USED_FOR_DISCOVERY: 0, SEQ_TOO_SHORT: 40}
    assert result.dataset.discovery_overlap["independent"] is True


# --- LD: the loader ----------------------------------------------------------------------------

def build_discovery_data(drafts, draft_id, demo) -> tuple[SpecAdapter, assemble.BuildResult]:
    """The applied adapter's build of the dataset discovery ran on."""
    adapter = SpecAdapter.from_definition(read_definition(drafts.path(draft_id)),
                                          reserved=base.builtins())
    with base.override(adapter):
        return adapter, assemble.build(manifest.load(demo.manifest_path))


def test_ld01_02_training_units_have_no_value_and_are_counted(applied):
    drafts, did, run_id, demo = applied
    adapter, result = build_discovery_data(drafts, did, demo)
    ds = result.dataset
    units = os.path.join(drafts.path(did), "learned", "_runs", run_id, "units.u64")
    with open(units, "rb") as fh:
        held = UnitSet.from_bytes(fh.read()).contains(unit_ids64([u.id for u in ds.units]))
    assert 0 < held.mean() < 1
    for name in ("disc_kmer_ctgac", "disc_kmer_atgat", "disc_kmer_gcgcg"):
        feature = ds.hypotheses[name]
        assert feature.missing.tolist() == held.tolist()
        assert all(np.isfinite(v).all() for v, gone in zip(feature.values, held, strict=True)
                   if not gone)
    summary = validate.summary_of(result, adapter)
    dropped = {f.name: dict(f.dropped) for f in summary.features}
    assert dropped["disc_kmer_ctgac"] == {USED_FOR_DISCOVERY: int(held.sum()), SEQ_TOO_SHORT: 0}
    assert dropped["last3"] == {}
    assert summary.discovery_overlap == {"run": run_id, "n_overlap": int(held.sum()),
                                         "fraction": float(held.mean()), "independent": False}


def test_ld04_loading_never_needs_the_discovery_package(applied, monkeypatch):
    drafts, did, _, demo = applied
    for name in [m for m in sys.modules if m.startswith("data.discovery")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "data.discovery", None)
    _, result = build_discovery_data(drafts, did, demo)
    assert "disc_kmer_ctgac" in result.dataset.hypotheses


def test_ld05_export_and_import_keep_the_learned_files(applied, tmp_path):
    drafts, did, _, _ = applied
    store = str(tmp_path / "store")
    ref = publish.publish(drafts.path(did), store, NAME, VERSION)
    data = publish.export_zip(store, NAME, VERSION)
    imported = publish.import_zip(data, drafts)
    original = read_definition(drafts.path(did))
    again = read_definition(drafts.path(imported.id))
    assert dict(again.learned) == dict(original.learned) and original.learned
    assert again.definition_hash == original.definition_hash == ref.definition_hash
    assert discovered.definition_problems(again, s.check(again.spec_text)) == []
