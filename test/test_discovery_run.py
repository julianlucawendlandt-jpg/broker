"""Discovery runs: the unit order (OR-01 .. OR-05), the output checks (EC-01 .. EC-07), strength
and stopping (ST-01 .. ST-07) and run_discovery (DS-01 .. DS-07); discovery spec section 7,
deviations in docs/DISCOVERY_SPEC_CHANGES.md. DS-08 (apply "auto") is a service test. The
redundancy check EC-08 (RD-01 .. RD-07): discovery modules spec 5.1,
docs/DISCOVERY_MODULES_SPEC_CHANGES.md."""
from __future__ import annotations

import dataclasses
import json
import os
import shutil
import time

import numpy as np
import pytest
from discovery_draft import dataset, make_draft

from data.adapters.build import discover as D
from data.adapters.utils.discovery import (BudgetExceeded, CandidateSet, DiscoveryData,
                                           DiscoveryError, MergedCandidate, drop_redundant)
from data.adapters.utils.unitset import UnitSet, unit_ids64
from data.discovery.testing import (FIXED_SET, FixedDiscoveryModule, RandomKmerDiscoveryModule,
                                    kmer_candidate)

B = 5
SCHEME = D.SchemeRequest(type="adaptive", seed=7, cap=0.5, schedule=(0.25,),
                         strength=D.StrengthSpec(b=B))
EMPTY = CandidateSet(())


def request(module, **kw) -> D.DiscoveryRequest:
    return D.DiscoveryRequest(module=module.info.name, params=kw.pop("params", {}),
                              scheme=kw.pop("scheme", SCHEME), **kw)


def run(drafts, draft_id, module, req=None, **kw) -> D.RunInfo:
    return D.run_discovery(drafts.path(draft_id), module, req or request(module),
                           min_subsample_units=10, **kw)


def files_of(drafts, draft_id, run_id) -> dict[str, bytes]:
    folder = os.path.join(D.runs_dir(drafts.path(draft_id)), run_id)
    out = {}
    for name in sorted(os.listdir(folder)):
        with open(os.path.join(folder, name), "rb") as fh:
            out[name] = fh.read()
    return out


def candidates(drafts, draft_id, run_id) -> dict:
    return json.loads(files_of(drafts, draft_id, run_id)[D.CANDIDATES_FILE])


@pytest.fixture
def draft(tmp_path):
    return make_draft(str(tmp_path / "home"))


def small_data(n: int = 20) -> DiscoveryData:
    rng = np.random.default_rng(0)
    return DiscoveryData(unit_keys=[f"u{k}" for k in range(n)],
                         sequences=["".join(rng.choice(list("ACGT"), 30)) for _ in range(n)],
                         alphabet="ACGT", counts=np.zeros((1, n, 4), dtype=np.int64),
                         bin_labels=("0", "1", "2", "3"), replicate_ids=("R1",))


# --- OR: the unit order ------------------------------------------------------------------------

def test_or01_order_depends_on_seed_and_ids_only():
    ids = unit_ids64([f"u{k}" for k in range(500)])
    order = D.order_units(ids, 3)
    assert np.array_equal(order, D.order_units(ids, 3))
    assert not np.array_equal(order, D.order_units(ids, 4))
    perm = np.random.default_rng(1).permutation(len(ids))
    assert np.array_equal(ids[perm][D.order_units(ids[perm], 3)], ids[order])


def test_or02_the_order_ignores_profiles(tmp_path):
    seen = []
    for delta in (0.0, 3.0):        # the same leaders, other reads
        drafts, did = make_draft(str(tmp_path / f"d{delta}"), delta=delta)
        module = FixedDiscoveryModule([FIXED_SET])
        run(drafts, did, module)
        seen.append(module.calls[0].unit_keys.tolist())
    assert seen[0] == seen[1]


def test_or03_each_prefix_contains_the_previous(draft):
    drafts, did = draft
    module = FixedDiscoveryModule([FIXED_SET, EMPTY])        # WEAK everywhere: runs to cap
    info = run(drafts, did, module)
    steps = [module.calls[0], module.calls[1 + B]]
    n = 2 * len(steps[0].unit_keys)
    assert [len(s.unit_keys) for s in steps] == [n // 2, n] and info.stop == "CAP"
    assert steps[1].unit_keys[:n // 2].tolist() == steps[0].unit_keys.tolist()


@pytest.mark.parametrize("schedule, cap", [((0.2, 0.1), 0.5), ((0.6,), 0.5), ((), 0.5),
                                           ((0.1,), 0.9), (tuple([0.01 * k for k in
                                                                  range(1, 12)]), 0.5)])
def test_or04_bad_schedules_are_refused(schedule, cap):
    scheme = dataclasses.replace(SCHEME, schedule=schedule, cap=cap)
    assert D.request_problems(request(FixedDiscoveryModule([EMPTY]), scheme=scheme))


def test_or04_run_refuses_params_and_schedule(draft):
    drafts, did = draft
    module = RandomKmerDiscoveryModule()
    with pytest.raises(DiscoveryError) as err:
        run(drafts, did, module, request(module, params={"k": 2},
                                         scheme=dataclasses.replace(SCHEME, schedule=(0.6,))))
    assert err.value.code == "PARAMS_INVALID" and len(err.value.problems) == 2


def test_or05_cap_is_appended_once():
    assert D.steps_of(SCHEME) == (0.25, 0.5)
    assert D.steps_of(dataclasses.replace(SCHEME, schedule=(0.25, 0.5))) == (0.25, 0.5)
    assert D.steps_of(dataclasses.replace(SCHEME, type="blind")) == (1.0,)


# --- EC: output checks -------------------------------------------------------------------------

LONG = "x" * 81


@pytest.mark.parametrize("output, kw", [
    (["not a set"], {}),                                                      # EC-01
    (FIXED_SET, {"max_candidates": 2}),                                       # EC-01
    (CandidateSet((kmer_candidate("CTGAC"), kmer_candidate("CTGAC"))), {}),   # EC-02
    (CandidateSet((dataclasses.replace(kmer_candidate("CTGAC"), canonical_key="a b"),)), {}),
    (CandidateSet((dataclasses.replace(kmer_candidate("CTGAC"), label=LONG),)), {}),  # EC-06
    (CandidateSet((dataclasses.replace(kmer_candidate("CTGAC"), artifact={"k": {1}}),)), {}),
    (CandidateSet(FIXED_SET.candidates, {f"d{k}": k for k in range(33)}), {}),
])
def test_ec01_02_06_malformed_output_fails_the_run(draft, output, kw):
    drafts, did = draft
    module = FixedDiscoveryModule([output])
    with pytest.raises(DiscoveryError) as err:
        run(drafts, did, module, request(module, **kw))
    assert err.value.code == "DISCOVERY_MODULE_CONTRACT_VIOLATION"


def test_ec03_04_05_bad_candidates_are_dropped_with_a_reason(draft):
    drafts, did = draft
    bad_kind = dataclasses.replace(kmer_candidate("AAA"), canonical_key="bad_kind",
                                   artifact={"kind": "rule", "schema": 1})
    too_short = kmer_candidate("ACGTA")
    too_short = dataclasses.replace(too_short, canonical_key="too_short", artifact={
        **too_short.artifact, "window": {"anchor": "start", "start": 100, "end": None}})
    constant = kmer_candidate("A" * 12)
    module = FixedDiscoveryModule([CandidateSet((bad_kind, too_short, constant,
                                                 kmer_candidate("CTGAC")))])
    info = run(drafts, did, module)
    found = candidates(drafts, did, info.run_id)
    assert {d["key"]: d["drop_reason"] for d in found["dropped"]} == {
        "bad_kind": "INVALID_ARTIFACT", "too_short": "NON_FINITE",
        "kmer:AAAAAAAAAAAA": "CONSTANT"}
    assert [c["key"] for c in found["candidates"]] == ["kmer:CTGAC"]


def test_ec07_merge_must_name_members_of_their_sets():
    def merge(sets):        # claims set 1 holds the reference's own candidate object
        c = sets[0].candidates[0]
        return [MergedCandidate(c.canonical_key, c.label, (0, 1), {0: c, 1: c})]
    module = FixedDiscoveryModule([EMPTY], merge=merge)
    with pytest.raises(DiscoveryError) as err:
        D.measure_strength(module, small_data(), FIXED_SET, D.StrengthSpec(b=5), 1, 0, {},
                           D.Limits(10, 200))
    assert err.value.code == "DISCOVERY_MODULE_CONTRACT_VIOLATION"


# --- ST: strength and stopping -----------------------------------------------------------------

A = CandidateSet((kmer_candidate("CTGAC"),))


@pytest.mark.parametrize("hits, status", [(9, "STRONG"), (7, "WEAK")])
def test_st01_02_strength_is_the_share_of_subsamples(hits, status):
    module = FixedDiscoveryModule([A] * hits + [EMPTY] * (10 - hits))
    strength = D.measure_strength(module, small_data(), A, D.StrengthSpec(b=10), 1, 0, {},
                                  D.Limits(10, 200))
    assert strength == {"kmer:CTGAC": hits / 10}
    assert D.status_of(strength["kmer:CTGAC"], 0.8) == status


def test_st03_stable_strong_candidates_saturate(draft):
    drafts, did = draft
    scheme = dataclasses.replace(SCHEME, schedule=(0.1, 0.2, 0.4))
    module = FixedDiscoveryModule([A])
    info = run(drafts, did, module, request(module, scheme=scheme))
    assert (info.stop, info.consumption["steps"], info.consumption["fraction"]) == (
        "SATURATED", 2, 0.2)


def test_st04_a_new_key_or_a_large_change_continues():
    assert D.stop_after({"a": 1.0}, {"a": 1.0, "b": 1.0}, 0.8, 0.05) is None
    assert D.stop_after({"a": 0.8}, {"a": 0.9}, 0.8, 0.05) is None
    assert D.stop_after({"a": 0.9, "b": 1.0}, {"a": 0.95}, 0.8, 0.05) == "SATURATED"
    assert D.stop_after(None, {"a": 1.0}, 0.8, 0.05) is None


def test_st05_never_saturating_stops_at_the_cap(draft):
    drafts, did = draft
    info = run(drafts, did, FixedDiscoveryModule([A, EMPTY]))
    assert (info.stop, info.consumption["fraction"]) == ("CAP", SCHEME.cap)


def test_st06_two_empty_steps_stop_with_empty(draft):
    drafts, did = draft
    scheme = dataclasses.replace(SCHEME, schedule=(0.1, 0.2, 0.4))
    module = FixedDiscoveryModule([EMPTY])
    info = run(drafts, did, module, request(module, scheme=scheme))
    assert (info.stop, info.consumption["steps"], info.n_candidates) == ("EMPTY", 2, 0)


def test_st07_a_module_merge_matches_candidates():
    other = CandidateSet((kmer_candidate("GTCAG"),))         # the reverse complement

    def merge(sets):
        ref = sets[0].candidates[0]
        members = {j: cs.candidates[0] for j, cs in enumerate(sets) if cs.candidates}
        return [MergedCandidate(ref.canonical_key, ref.label, tuple(members), members)]
    module = FixedDiscoveryModule([other], merge=merge)
    strength = D.measure_strength(module, small_data(), A, D.StrengthSpec(b=5), 1, 0, {},
                                  D.Limits(10, 200))
    assert strength == {"kmer:CTGAC": 1.0}


# --- RD: the redundancy check (EC-08) ---------------------------------------------------------

def correlated(n: int = 20_000, seed: int = 0) -> dict[str, np.ndarray]:
    """Values with Spearman rho A-B and B-C about 0.95, A-C about 0.8 (normal scores: Spearman
    rho = 6 / pi * asin(r / 2)), and D about 0.5 with A."""
    rng = np.random.default_rng(seed)
    z1, z2, z3 = rng.normal(size=(3, n))
    theta = np.arccos(2 * np.sin(0.8 * np.pi / 6))            # Pearson r for Spearman 0.8
    half = 2 * np.sin(0.5 * np.pi / 6)                        # Pearson r for Spearman 0.5
    return {"A": z1, "B": np.cos(theta / 2) * z1 + np.sin(theta / 2) * z2,
            "C": np.cos(theta) * z1 + np.sin(theta) * z2,
            "D": half * z1 + np.sqrt(1 - half ** 2) * z3}


def walk(values: dict, scores: dict, rho: float = 0.9, seed: int = 0) -> dict:
    keys = list(values)
    found = drop_redundant(np.array([values[k] for k in keys]),
                           np.array([scores[k] for k in keys]), keys, rho,
                           np.random.default_rng(seed))
    return {r.key: (r.kept, r.of) for r in found}


def test_rd01_identical_values_keep_the_higher_score():
    x = np.random.default_rng(1).normal(size=500)
    assert walk({"low": x, "high": x.copy()}, {"low": 0.01, "high": 0.02}) == {
        "high": (True, None), "low": (False, "high")}


def test_rd02_anticorrelation_counts():
    v = correlated()
    out = walk({"A": v["A"], "negB": -v["B"]}, {"A": 2.0, "negB": 1.0})
    assert out == {"A": (True, None), "negB": (False, "A")}


def test_rd03_moderate_correlation_keeps_both():
    v = correlated()
    assert walk({"A": v["A"], "D": v["D"]}, {"A": 2.0, "D": 1.0}) == {
        "A": (True, None), "D": (True, None)}


def test_rd04_only_kept_candidates_are_compared():
    v = correlated()
    out = walk({k: v[k] for k in "ABC"}, {"A": 3.0, "B": 2.0, "C": 1.0})
    assert out == {"A": (True, None), "B": (False, "A"), "C": (True, None)}


def test_rd05_rho_one_keeps_everything():
    x = np.arange(100.0)
    assert all(kept for kept, _ in walk({"a": x, "b": x, "c": -x}, dict.fromkeys("abc", 1.0),
                                        rho=1.0).values())


def test_rd06_deterministic_and_ties_ordered_by_key():
    v = correlated(n=30_000)
    scores = {"B": 1.0, "A": 1.0, "C": 1.0}
    first = drop_redundant(np.array([v[k] for k in "BAC"]), np.array([1.0] * 3), list("BAC"),
                           0.9, np.random.default_rng(3))
    again = drop_redundant(np.array([v[k] for k in "BAC"]), np.array([1.0] * 3), list("BAC"),
                           0.9, np.random.default_rng(3))
    assert first == again and [r.key for r in first] == ["A", "B", "C"]
    assert walk({k: v[k] for k in "BAC"}, scores, seed=3) == {
        "A": (True, None), "B": (False, "A"), "C": (True, None)}


def test_rd07_strength_is_measured_for_kept_candidates_only(draft, monkeypatch):
    drafts, did = draft
    seen = []
    measure = D.measure_strength

    def spy(module, prefix, reference, *args, **kw):
        seen.append({c.canonical_key for c in reference.candidates})
        return measure(module, prefix, reference, *args, **kw)

    monkeypatch.setattr(D, "measure_strength", spy)
    twin = dataclasses.replace(kmer_candidate("CTGAC", score=0.5), canonical_key="twin")
    module = FixedDiscoveryModule([CandidateSet((kmer_candidate("CTGAC", score=1.0), twin,
                                                 kmer_candidate("ATGAT")))])
    info = run(drafts, did, module)
    assert seen and all(keys == {"kmer:CTGAC", "kmer:ATGAT"} for keys in seen)
    found = candidates(drafts, did, info.run_id)
    assert [(d["key"], d["drop_reason"], d["of"]) for d in found["dropped"]] == [
        ("twin", "REDUNDANT", "kmer:CTGAC")]
    assert {c["key"] for c in found["candidates"]} == {"kmer:CTGAC", "kmer:ATGAT"}


# --- DS: run_discovery -------------------------------------------------------------------------

def test_ds01_runs_are_reproducible(draft):
    drafts, did = draft
    first = run(drafts, did, RandomKmerDiscoveryModule())
    before = files_of(drafts, did, first.run_id)
    shutil.rmtree(os.path.join(D.runs_dir(drafts.path(did)), first.run_id))
    again = run(drafts, did, RandomKmerDiscoveryModule())
    assert (again.run_id, again.stop) == (first.run_id, first.stop)
    assert files_of(drafts, did, again.run_id) == before


def test_ds02_every_input_changes_the_run_id(draft):
    drafts, did = draft
    module = FixedDiscoveryModule([A])
    ids = {run(drafts, did, module).run_id}
    variants = [(FixedDiscoveryModule([A], name="test_other"), {}),
                (FixedDiscoveryModule([A], version="0.2.0"), {}),
                (module, {"scheme": dataclasses.replace(SCHEME, seed=8)}),
                (module, {"scheme": dataclasses.replace(SCHEME, redundancy_rho=0.95)}),
                (module, {"max_candidates": 100})]
    for mod, kw in variants:
        ids.add(run(drafts, did, mod, request(mod, **kw)).run_id)
    kmer = RandomKmerDiscoveryModule()
    ids |= {run(drafts, did, kmer, request(kmer, params={"n": n})).run_id for n in (3, 4)}
    root = drafts.path(did)
    with open(os.path.join(root, "adapter.yaml"), encoding="utf-8") as fh:
        text = fh.read()
    drafts.write_file(did, "adapter.yaml", text.replace("default: 1\n", "default: 2\n"))
    ids.add(run(drafts, did, module).run_id)                  # the data-contract hash
    D.replace_data(drafts, did, dataset(400, 2), 1 << 30)
    ids.add(run(drafts, did, module).run_id)                  # the data
    assert len(ids) == 10


def test_ds03_a_module_without_profiles_never_sees_counts(draft):
    drafts, did = draft
    module = FixedDiscoveryModule([A], uses_profiles=False)
    info = run(drafts, did, module, request(module, scheme=dataclasses.replace(
        SCHEME, type="blind")))
    assert module.calls and all(d.counts is None for d in module.calls)
    run_json = json.loads(files_of(drafts, did, info.run_id)[D.RUN_FILE])
    assert run_json["outcome_blind"] is True and run_json["consumption"]["fraction"] == 1.0


def test_ds03_blind_is_refused_for_a_module_that_sees_profiles(draft):
    drafts, did = draft
    module = FixedDiscoveryModule([A])
    with pytest.raises(DiscoveryError) as err:
        run(drafts, did, module, request(module, scheme=dataclasses.replace(SCHEME,
                                                                            type="blind")))
    assert err.value.code == "SCHEME_NOT_ALLOWED"


def test_ds04_a_module_sees_consumed_units_only(draft):
    drafts, did = draft
    module = FixedDiscoveryModule([A, EMPTY])
    info = run(drafts, did, module)
    consumed = UnitSet.from_bytes(files_of(drafts, did, info.run_id)[D.UNITS_FILE])
    steps = [module.calls[0], module.calls[1 + B]]
    for k, data in enumerate(module.calls):
        assert consumed.contains(unit_ids64(data.unit_keys.tolist())).all()
        step = steps[0] if k <= B else steps[1]
        assert set(data.unit_keys.tolist()) <= set(step.unit_keys.tolist())
    assert len(consumed) == len(steps[1].unit_keys)


def test_ds05_discovery_data_is_read_only(draft):
    drafts, did = draft
    module = FixedDiscoveryModule([A])
    run(drafts, did, module)
    data = module.calls[0]
    for array in (data.counts, data.unit_keys):
        with pytest.raises(ValueError):
            array[0] = array[1]


class _Slow(FixedDiscoveryModule):
    def extract(self, data, params, budget, rng):
        time.sleep(0.05)
        budget.check()
        return super().extract(data, params, budget, rng)


def test_ds06_a_slow_module_exceeds_its_budget(draft):
    drafts, did = draft
    module = _Slow([A])
    with pytest.raises(BudgetExceeded):
        run(drafts, did, module, request(module, max_seconds_per_call=0.01))


def test_ds07_an_existing_run_is_returned_unchanged(draft):
    drafts, did = draft
    first = run(drafts, did, FixedDiscoveryModule([A]))
    module = FixedDiscoveryModule([A])
    again = run(drafts, did, module)
    assert again == dataclasses.replace(first, reused=True) and module.calls == []
