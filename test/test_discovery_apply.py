"""Applying and clearing discovery runs (AP-01 .. AP-08), the checks V-10 .. V-16, CF-08 and
CF-09 (VD-01 .. VD-09) and learned features in the loader (LD-01 .. LD-05); discovery spec
sections 5.4, 7.5 and 8, deviations in docs/DISCOVERY_SPEC_CHANGES.md."""
from __future__ import annotations

import dataclasses
import json
import os
import random
import re
import sys

import numpy as np
import pytest
from discovery_draft import NAME, VERSION, make_draft

from data import assemble, manifest
from data.adapters import base
from data.adapters.build import discover as D
from data.adapters.build import drafts as drafts_module
from data.adapters.build import publish, validate
from data.adapters.load.adapter import SpecAdapter
from data.adapters.utils import discovered
from data.adapters.utils import spec as s
from data.adapters.utils.definition import read_definition, tree_hash
from data.adapters.utils.discovery import Candidate, CandidateSet, DiscoveryError
from data.adapters.utils.errors import SpecError
from data.adapters.utils.learned import SEQ_TOO_SHORT, USED_FOR_DISCOVERY
from data.adapters.utils.unitset import UnitSet, unit_ids64
from data.discovery.testing import FIXED_SET, FixedDiscoveryModule, kmer_candidate

SCHEME = D.SchemeRequest(type="adaptive", seed=7, cap=0.5, schedule=(0.25,),
                         strength=D.StrengthSpec(b=5))
KEYS = sorted(c.canonical_key for c in FIXED_SET.candidates)    # equal strength: key order


def run(drafts, draft_id, found=FIXED_SET, seed=7) -> str:
    module = FixedDiscoveryModule([found])
    request = D.DiscoveryRequest(module=module.info.name, params={},
                                 scheme=dataclasses.replace(SCHEME, seed=seed))
    return D.run_discovery(drafts.path(draft_id), module, request,
                           min_subsample_units=10).run_id


def text_of(drafts, draft_id) -> str:
    return drafts.read_file(draft_id, "adapter.yaml")


def owned(drafts, draft_id) -> tuple[list[str], list[str]]:
    spec = s.check(text_of(drafts, draft_id))
    return ([f.name for f in spec.features if f.origin is not None],
            [c.name for c in spec.catalog if c.origin is not None])


def codes(drafts, draft_id) -> set[str]:
    return {p.split(":")[0] for p in drafts.get(draft_id).problems}


@pytest.fixture
def applied(tmp_path):
    drafts, did = make_draft(str(tmp_path / "home"))
    run_id = run(drafts, did)
    D.apply_run(drafts, did, run_id, D.AllStrong())
    return drafts, did, run_id


# --- AP: apply and clear -----------------------------------------------------------------------

def test_ap01_apply_writes_files_entries_and_block(applied):
    drafts, did, run_id = applied
    names = ["disc_kmer_atgat", "disc_kmer_ctgac", "disc_kmer_gcgcg"]
    assert owned(drafts, did) == (names, [n.upper() for n in names])
    files = {rel for rel, _ in drafts.get(did).files if rel.startswith("learned/")}
    assert {f"learned/{n}.json" for n in names} | {
        f"learned/_runs/{run_id}/units.u64", f"learned/_runs/{run_id}/run.json"} <= files
    block = s.check(text_of(drafts, did)).discovery
    assert (block["run"], list(block["applied"]["keys"])) == (run_id, KEYS)
    assert drafts.get(did).problems == ()


def test_ap02_a_second_run_replaces_the_first(applied):
    drafts, did, first = applied
    second = run(drafts, did, CandidateSet((kmer_candidate("TTTGA"),)), seed=8)
    D.apply_run(drafts, did, second, D.Keys(("kmer:TTTGA",)))
    assert owned(drafts, did) == (["disc_kmer_tttga"], ["DISC_KMER_TTTGA"])
    assert os.listdir(D.runs_dir(drafts.path(did))) == [second]
    assert not any(first in rel for rel, _ in drafts.get(did).files)
    assert drafts.get(did).problems == ()


def _variant(text: str, rng: random.Random) -> str:
    """The text with comment and blank lines inserted at random places."""
    lines = text.splitlines(keepends=True)
    for _ in range(rng.randint(1, 12)):
        k = rng.randint(1, len(lines))
        lines.insert(k, rng.choice(["\n", "# a remark\n", "  # indented remark\n"]))
    return "".join(lines)


def _subsequence(part: list[str], whole: list[str]) -> bool:
    it = iter(whole)
    return all(line in it for line in part)


def test_ap03_hand_written_lines_are_never_touched(applied):
    drafts, did, run_id = applied
    D.clear_discovery(drafts, did)
    base_text = text_of(drafts, did)
    rng = random.Random(3)
    for _ in range(6):
        variant = _variant(base_text, rng)
        drafts.write_file(did, "adapter.yaml", variant)
        D.apply_run(drafts, did, run_id, D.TopN(rng.randint(1, 3)))
        assert _subsequence(variant.splitlines(), text_of(drafts, did).splitlines())
        D.clear_discovery(drafts, did)
        assert text_of(drafts, did) == variant


def test_ap03_hand_written_entries_after_owned_ones_stay(applied):
    drafts, did, run_id = applied
    extra = ("  - name: first3\n    role: hypothesis\n    source: {window: {of: seq, first: 3, "
             "alphabet: dna}}\n    encode: {multi_categorical: {}}\n"
             "    cross_with_position: true\n    doc: The first three bases.\n")
    text = text_of(drafts, did).replace("catalog:\n", extra + "\ncatalog:\n", 1)
    drafts.write_file(did, "adapter.yaml", text)
    D.apply_run(drafts, did, run_id, D.TopN(1))
    after = text_of(drafts, did)
    assert extra in after and owned(drafts, did)[0] == ["disc_kmer_atgat"]


def test_ap04_unknown_dropped_or_weak_keys_are_refused(applied):
    drafts, did, _ = applied
    weak = run(drafts, did, CandidateSet((kmer_candidate("CTGAC"),)), seed=9)
    with open(os.path.join(D.runs_dir(drafts.path(did)), weak, D.CANDIDATES_FILE),
              encoding="utf-8") as fh:
        found = json.load(fh)
    found["candidates"][0]["status"] = "WEAK"
    for selection in (D.Keys(("kmer:NOPE",)), D.TopN(1)):
        with pytest.raises(DiscoveryError) as err:
            D.select(found["candidates"], found["dropped"], selection)
        assert err.value.code == "CANDIDATE_UNKNOWN"
    assert D.select(found["candidates"], [], D.TopN(1, include_weak=True)) == (
        ["kmer:CTGAC"], True)


def test_ap05_a_stale_run_is_refused(applied):
    drafts, did, run_id = applied
    drafts.write_file(did, "adapter.yaml",
                      text_of(drafts, did).replace("default: 1\n", "default: 2\n"))
    with pytest.raises(DiscoveryError) as err:
        D.apply_run(drafts, did, run_id, D.AllStrong())
    assert err.value.code == "RUN_STALE"


def test_ap06_a_name_clash_changes_nothing(applied):
    drafts, did, _ = applied
    three = dataclasses.replace(kmer_candidate("CTGAC"), canonical_key="3")
    clash = run(drafts, did, CandidateSet((three,)), seed=9)
    before = tree_hash(drafts.path(did))
    with pytest.raises(DiscoveryError) as err:
        D.apply_run(drafts, did, clash, D.AllStrong(), name_prefix="last")
    assert err.value.code == "FEATURE_NAME_CLASH"
    assert tree_hash(drafts.path(did)) == before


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


def test_ap07_clear_removes_every_owned_part(applied):
    drafts, did, _ = applied
    D.clear_discovery(drafts, did)
    assert owned(drafts, did) == ([], [])
    assert s.check(text_of(drafts, did)).discovery is None
    assert not any(rel.startswith("learned") for rel, _ in drafts.get(did).files)
    assert drafts.get(did).problems == ()


def test_ap08_a_failed_write_leaves_the_draft_unchanged(applied, monkeypatch):
    drafts, did, _ = applied
    second = run(drafts, did, CandidateSet((kmer_candidate("TTTGA"),)), seed=8)
    before = tree_hash(drafts.path(did))
    real = os.replace

    def failing(src, dst):
        if str(dst).endswith("adapter.yaml"):
            raise OSError("disk full")
        real(src, dst)
    monkeypatch.setattr(drafts_module.os, "replace", failing)
    with pytest.raises(OSError):
        D.apply_run(drafts, did, second, D.AllStrong())
    monkeypatch.undo()
    assert tree_hash(drafts.path(did)) == before and drafts.get(did).problems == ()


def test_file_api_refuses_learned_paths(applied):
    drafts, did, _ = applied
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
    drafts, did, run_id = applied
    mutate(drafts, did, run_id)
    assert code in codes(drafts, did), drafts.get(did).problems


def test_vd_publish_refuses_a_broken_discovery(applied, tmp_path):
    drafts, did, _ = applied
    _yaml("doc: k-mer CTGAC (discovered, STRONG)", "doc: my own words")(drafts, did, None)
    with pytest.raises(SpecError, match="DISCOVERED_ENTRY_MODIFIED"):
        publish.publish(drafts.path(did), str(tmp_path / "store"), NAME, VERSION)


def _pwm(key: str, start: int) -> Candidate:
    """A PWM in the window start .. start + 6: no value for leaders shorter than start + 4."""
    return Candidate(canonical_key=key, label=key, score=0.0, support=0, artifact={
        "kind": "pwm", "schema": 1, "alphabet": "ACGT", "aggregate": "max",
        "log_odds": np.eye(4).tolist(), "window": {"anchor": "start", "start": start,
                                                   "end": start + 6}})


def test_vd08_09_ld03_conformance_and_warnings_of_learned_features(tmp_path):
    """CF-08 passes; a fixture without a value for a learned feature warns FIXTURE_ALL_DROPPED
    (CF-09), one with most units without a value LEARNED_FEATURE_SPARSE (LD-03)."""
    drafts, did = make_draft(str(tmp_path / "home"), fixture_lengths=(20, 30))
    found = CandidateSet((kmer_candidate("CTGAC"), _pwm("pwm:late", 24), _pwm("pwm:never", 30)))
    D.apply_run(drafts, did, run(drafts, did, found), D.AllStrong())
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

def build_discovery_data(drafts, draft_id) -> tuple[SpecAdapter, assemble.BuildResult]:
    """The applied adapter's build of the draft's own discovery data."""
    root = drafts.path(draft_id)
    adapter = SpecAdapter.from_definition(read_definition(root), reserved=base.builtins())
    with base.override(adapter):
        return adapter, assemble.build(manifest.load(os.path.join(D.data_dir(root),
                                                                  "manifest.toml")))


def test_ld01_02_training_units_have_no_value_and_are_counted(applied):
    drafts, did, run_id = applied
    adapter, result = build_discovery_data(drafts, did)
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
    drafts, did, _ = applied
    for name in [m for m in sys.modules if m.startswith("data.discovery")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "data.discovery", None)
    _, result = build_discovery_data(drafts, did)
    assert "disc_kmer_ctgac" in result.dataset.hypotheses


def test_ld05_export_and_import_keep_the_learned_files(applied, tmp_path):
    drafts, did, _ = applied
    store = str(tmp_path / "store")
    ref = publish.publish(drafts.path(did), store, NAME, VERSION)
    data = publish.export_zip(store, NAME, VERSION)
    imported = publish.import_zip(data, drafts)
    original = read_definition(drafts.path(did))
    again = read_definition(drafts.path(imported.id))
    assert dict(again.learned) == dict(original.learned) and original.learned
    assert again.definition_hash == original.definition_hash == ref.definition_hash
    assert discovered.definition_problems(again, s.check(again.spec_text)) == []
