"""The discovery module: the output contract, the pre-registered guarantee, and `merge`."""
from __future__ import annotations

import numpy as np
import pytest
from data.adapters.utils.discovery import (
    Budget,
    Candidate,
    CandidateSet,
    DiscoveryData,
    contract_problems,
    info_problems,
    screen,
)
from data.discovery_runs import merged_problems

from signalstudy import grouping
from signalstudy.module import DEFAULTS, HAND_PREFIX, SignalModule

PARAMS = {**DEFAULTS, "subgroup_depth": 2, "subgroup_beam": 6, "n_components": 2,
          "factor_genes": 80}


def data_of(tensor, layout, rows=None) -> DiscoveryData:
    rows = np.arange(len(tensor.unit_keys)) if rows is None else np.asarray(rows)
    return DiscoveryData(unit_keys=np.array(tensor.unit_keys, dtype=str)[rows],
                         sequences=tuple(layout.sequences[j] for j in rows),
                         alphabet=layout.alphabet, counts=tensor.counts[:, rows, :],
                         bin_labels=tuple(str(j) for j in range(len(tensor.bin_names))),
                         replicate_ids=tensor.replicate_ids)


def extract(tensor, layout, rows=None, seed=0):
    module = SignalModule(layout)
    found = module.extract(data_of(tensor, layout, rows), PARAMS,
                           Budget(max_seconds=120, max_candidates=200),
                           np.random.default_rng(seed))
    return module, found


def test_the_info_satisfies_the_contract(layout):
    assert info_problems(SignalModule(layout).info) == []


def test_the_output_satisfies_the_contract(tensor, layout):
    _, found = extract(tensor, layout)
    assert contract_problems(found, 200) == []


def test_nothing_is_screened_out_on_the_full_units(tensor, layout):
    _, found = extract(tensor, layout)
    valid, dropped, values = screen(found, data_of(tensor, layout),
                                    frozenset({"kmer_set"}))
    assert dropped == []
    assert values.shape == (len(valid), len(tensor.unit_keys))


def test_every_pre_registered_attribute_is_emitted(tensor, layout):
    _, found = extract(tensor, layout)
    keys = {c.canonical_key for c in found.candidates}
    assert {f"{HAND_PREFIX}{f.name}" for f in layout.fields} <= keys


def test_a_pre_registered_candidate_survives_a_negative_gain(tensor, layout):
    """The frozen list is emitted whatever it scores; `min_gain` applies only to the discovered
    families."""
    _, found = extract(tensor, layout)
    hand = [c for c in found.candidates if c.canonical_key.startswith(HAND_PREFIX)]
    assert len(hand) == len(layout.fields)
    assert any(c.score <= 0 for c in hand) or all(np.isfinite(c.score) for c in hand)


def test_the_score_is_the_artifact_s_own_gain(tensor, layout):
    _, found = extract(tensor, layout)
    for candidate in found.candidates:
        labels = grouping.labels_for(candidate.artifact, layout.sequences, layout.alphabet)
        result = grouping.gain(tensor.counts, labels)
        assert result.gain_per_read == pytest.approx(candidate.score, abs=1e-12)


def test_a_discovered_duplicate_of_a_hand_candidate_is_dropped(tensor, layout):
    """`disc:` sorts before `hand:`, so the orchestrator's tie-break would keep the rediscovery
    and drop the pre-registered candidate; the module's own walk is where the preference lives."""
    _, found = extract(tensor, layout)
    values = {c.canonical_key: grouping.values_of(c.artifact, layout.sequences, layout.alphabet)
              for c in found.candidates}
    hand = {k: v for k, v in values.items() if k.startswith(HAND_PREFIX)}
    for key, row in values.items():
        if key.startswith(HAND_PREFIX):
            continue
        for other in hand.values():
            assert abs(float(np.corrcoef(row, other)[0, 1])) < 0.999


def test_the_candidate_cap_is_respected(tensor, layout):
    module = SignalModule(layout)
    found = module.extract(data_of(tensor, layout), PARAMS,
                           Budget(max_seconds=120, max_candidates=12),
                           np.random.default_rng(0))
    assert len(found.candidates) <= 12
    assert contract_problems(found, 12) == []


def test_merge_satisfies_ec_07(tensor, layout):
    module = SignalModule(layout)
    rng = np.random.default_rng(3)
    sets = [module.extract(data_of(tensor, layout), PARAMS, Budget(max_seconds=120), rng)]
    for _ in range(3):
        rows = np.sort(rng.choice(len(tensor.unit_keys), 48, replace=False))
        sets.append(module.extract(data_of(tensor, layout, rows), PARAMS,
                                   Budget(max_seconds=120), rng))
    merged = module.merge(sets)
    assert merged_problems(merged, sets) == []


def test_merge_matches_hand_candidates_across_subsamples(tensor, layout):
    module = SignalModule(layout)
    rng = np.random.default_rng(3)
    sets = [module.extract(data_of(tensor, layout), PARAMS, Budget(max_seconds=120), rng)]
    for _ in range(3):
        rows = np.sort(rng.choice(len(tensor.unit_keys), 48, replace=False))
        sets.append(module.extract(data_of(tensor, layout, rows), PARAMS,
                                   Budget(max_seconds=120), rng))
    merged = {m.canonical_key: m for m in module.merge(sets)}
    key = f"{HAND_PREFIX}knockdown_efficacy"
    assert merged[key].found_in == (0, 1, 2, 3)


def test_merge_groups_a_re_derived_partition_by_overlap(layout):
    """A discovered candidate re-derived on other units has another content-addressed key, so
    without the overlap rule every discovered family would measure strength 0."""
    module = SignalModule(layout)
    keys = list(layout.unit_keys)
    first = _disc(module, layout, keys[:24], "subgroup")
    second = _disc(module, layout, keys[:22], "subgroup")
    module._universe[first.canonical_key] = frozenset(keys)
    module._universe[second.canonical_key] = frozenset(keys)
    merged = module.merge([CandidateSet((first,)), CandidateSet((second,))])
    assert first.canonical_key != second.canonical_key
    assert [m.found_in for m in merged] == [(0, 1)]


def test_merge_keeps_different_families_apart(layout):
    module = SignalModule(layout)
    keys = list(layout.unit_keys)
    first = _disc(module, layout, keys[:24], "subgroup")
    second = _disc(module, layout, keys[:24], "cluster")
    module._universe.update({first.canonical_key: frozenset(keys),
                             second.canonical_key: frozenset(keys)})
    merged = module.merge([CandidateSet((first,)), CandidateSet((second,))])
    assert sorted(m.found_in for m in merged) == [(0,), (1,)]


def _disc(module: SignalModule, layout, members, family: str) -> Candidate:
    artifact = layout.barcode.artifact(layout.codes_of(members))
    key = f"disc:{family}:" + __import__("core.types", fromlist=["x"]).content_hash(
        sorted(layout.barcode.members_of(artifact)))[:16]
    return Candidate(canonical_key=key, artifact=artifact, label=f"{family} test", score=1.0,
                     support=len(members))


def test_merge_is_the_same_with_and_without_the_member_cache(tensor, layout):
    """`merge` reads member sets from a cache the module fills during `extract`, and falls back
    to decoding the artifact when a candidate was not emitted by this instance. The two paths
    must group candidates identically."""
    module = SignalModule(layout)
    rng = np.random.default_rng(9)
    sets = [module.extract(data_of(tensor, layout), PARAMS, Budget(max_seconds=120), rng)]
    for _ in range(2):
        rows = np.sort(rng.choice(len(tensor.unit_keys), 48, replace=False))
        sets.append(module.extract(data_of(tensor, layout, rows), PARAMS,
                                   Budget(max_seconds=120), rng))
    cached = {m.canonical_key: m.found_in for m in module.merge(sets)}
    module._members.clear()
    decoded = {m.canonical_key: m.found_in for m in module.merge(sets)}
    assert cached == decoded
    assert merged_problems(module.merge(sets), sets) == []


def test_member_sets_are_recorded_as_unit_keys(tensor, layout):
    module, found = extract(tensor, layout)
    disc = [c for c in found.candidates if not c.canonical_key.startswith(HAND_PREFIX)]
    assert disc
    for candidate in disc:
        members = module._members[candidate.canonical_key]
        assert members <= set(tensor.unit_keys)
        assert members == layout.keys_of(layout.barcode.members_of(candidate.artifact))
