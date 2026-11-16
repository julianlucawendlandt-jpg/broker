"""The discovery module gapped_pair: discovery modules spec 7.3, GP-01 .. GP-13 (deviations in
docs/DISCOVERY_MODULES_SPEC_CHANGES.md). Data from discovery_synth as for kmer_assoc, k = 3; the
recovery tests are statistical and marked slow, the contract tests run on 2,000 units."""
from __future__ import annotations

import dataclasses
import re
import time
import tracemalloc

import numpy as np
import pytest
from discovery_synth import Effect, Plant, holds_pair, make_dataset, spaced, spaced_pair
from scipy import stats

from data.adapters.utils.discovery import (Budget, BudgetExceeded, info_problems,
                                           params_problems, schema_problems)
from data.adapters.utils.learned import CANONICAL_KEY, score_artifact, validate_artifact
from data.adapters.utils.unitset import unit_ids64
from data.discovery.gapped_pair import DEFAULTS, GappedPairModule, Scored
from data.discovery.objectives import cross_rep_gain

N = 10_000
LETTERS = "ABCDEFGHIJKLMNOPQRST"
KEY = re.compile(r"gpair:(?P<a>\S+?)>(?P<b>\S+?)\[(?P<lo>\d+),(?P<hi>\d+)\]"
                 r"(%(?P<m>\d+)=(?P<r>\d+))?@all#presence\Z")


def extract(data, seed=0, budget=None, **params):
    return GappedPairModule().extract(data, {**DEFAULTS, **params}, budget or Budget(),
                                      np.random.default_rng(seed))


def pair_of(candidate) -> tuple[str, str]:
    return candidate.artifact["a"], candidate.artifact["b"]


@pytest.fixture(scope="module")
def data02():
    data = spaced_pair(N).data
    return data, extract(data)


@pytest.fixture(scope="module")
def small():
    return spaced_pair(2000).data


# --- Contract ----------------------------------------------------------------------------------

def test_gp01_info_and_defaults_are_valid():
    info = GappedPairModule().info
    assert info_problems(info) == [] and schema_problems(info.params_schema) == []
    assert params_problems(info.params_schema, info.defaults) == []
    assert (info.name, info.version, info.uses_profiles) == ("gapped_pair", "0.1.0", True)
    assert info.artifact_kinds == {"gapped_pair"} and 1 <= len(info.score_description) <= 120


def test_gp07_profiles_are_required(small):
    with pytest.raises(ValueError):
        extract(dataclasses.replace(small, counts=None))


def test_gp10_keys_artifacts_and_values(small):
    params = {**DEFAULTS, "min_support": 20}
    scored = Scored(small, params, Budget())
    by_key = {t.key: t for t in scored.tested}
    found = extract(small, min_support=20)
    assert found.candidates
    for c in found.candidates:
        m = KEY.match(c.canonical_key)
        assert m and CANONICAL_KEY.match(c.canonical_key)
        art = c.artifact
        assert (m["a"], m["b"], int(m["lo"]), int(m["hi"])) == (
            art["a"], art["b"], art["gap_min"], art["gap_max"])
        assert (None if m["m"] is None else (int(m["m"]), int(m["r"]))) == (
            None if art["modulus"] is None else (art["modulus"], art["residue"]))
        assert validate_artifact(dict(art), small.alphabet) == []
        values = score_artifact(art, small.sequences, small.alphabet)
        assert np.array_equal(values, scored.values(by_key[c.canonical_key]), equal_nan=True)
        assert c.support == int(np.nansum(values)) and len(c.label) <= 80


def presence(kmer: str, data) -> np.ndarray:
    artifact = {"kind": "kmer_set", "schema": 1, "k": len(kmer), "kmers": [kmer],
                "mode": "presence"}
    return score_artifact(artifact, data.sequences, data.alphabet)


def test_gp11_scores_equal_the_explicit_incremental_gain(small):
    params = {**DEFAULTS, "min_support": 20, "gap_max": 12, "gap_block": 4}
    scored = Scored(small, params, Budget())
    ids = unit_ids64(small.unit_keys.tolist())
    rng = np.random.default_rng(11)
    for j in rng.choice(len(scored.tested), 100, replace=False):
        t = scored.tested[j]
        artifact = scored.candidate(t).artifact
        coarse = (2 * presence(artifact["a"], small) + presence(artifact["b"], small)).astype(int)
        held = score_artifact(artifact, small.sequences, small.alphabet)
        fine = np.where(coarse == 3, 3 + np.nan_to_num(held), coarse).astype(int)
        fine[np.isnan(held)] = -1
        expected = cross_rep_gain(small.counts, fine, baseline_groups=coarse, unit_ids=ids)
        assert t.score == pytest.approx(expected.gain_per_read, abs=1e-9)


class Counting(Budget):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.calls = 0

    def check(self):
        self.calls += 1
        super().check()


def test_gp12_budget(small):
    assert len(extract(small, min_support=20, budget=Budget(max_candidates=5)).candidates) == 5
    budget = Counting()
    found = extract(small, min_support=20, seed_top=10, budget=budget)
    assert budget.calls >= found.diagnostics["n_seeds"] == 10
    with pytest.raises(BudgetExceeded):
        extract(small, budget=Budget(max_seconds=0.0, started=time.monotonic() - 1))


# --- Recovery (statistical) --------------------------------------------------------------------

@pytest.mark.slow
def test_gp02_the_spaced_pair_is_top(data02):
    assert holds_pair(data02[1].candidates[0].artifact, "ACG", "TTA", 7)


@pytest.mark.slow
def test_gp03_a_periodic_spacing_is_found():
    plants = [Plant("ACG" + "." * n + "TTA", 0.01) for n in range(31)]
    data = make_dataset(N, (50, 200), "ACGT", seed=3, plant=plants,
                        effects=[Effect(spaced("ACG", "TTA", range(0, 31, 3)), 1.0)]).data
    top = extract(data).candidates[0]
    assert pair_of(top) == ("ACG", "TTA")
    assert (top.artifact["modulus"], top.artifact["residue"]) == (3, 0)


@pytest.mark.slow
def test_gp04_presence_alone_is_not_an_arrangement():
    data = make_dataset(N, (50, 200), "ACGT", seed=4,
                        plant=[Plant("ACG.......TTA", 0.1), Plant("ACG", 0.3), Plant("TTA", 0.3)],
                        effects=[Effect(lambda s: "ACG" in s and "TTA" in s, 1.0)]).data
    assert not [c for c in extract(data).candidates
                if pair_of(c) == ("ACG", "TTA") and c.score > 0.002]


@pytest.mark.slow
@pytest.mark.parametrize("seed", range(1, 6))
def test_gp05_no_effect_no_score(seed):
    data = make_dataset(N, (50, 200), "ACGT", seed=seed).data
    assert all(c.score < 0.002 for c in extract(data).candidates)


@pytest.mark.slow
def test_gp06_any_alphabet():
    data = spaced_pair(N, alphabet=LETTERS, a="QDK", b="RST").data
    top = extract(data).candidates[0]
    assert pair_of(top) == ("QDK", "RST")
    assert validate_artifact(dict(top.artifact), LETTERS) == []


@pytest.mark.slow
def test_gp08_deterministic(data02):
    data, first = data02
    again = extract(data)
    assert again.candidates == first.candidates
    assert {**again.diagnostics, "seconds": 0} == {**first.diagnostics, "seconds": 0}


@pytest.mark.slow
def test_gp09_returned_candidates_are_not_redundant(data02):
    data, found = data02
    values = [score_artifact(c.artifact, data.sequences) for c in found.candidates]
    for i in range(len(values)):
        for j in range(i):
            rho = stats.spearmanr(values[i], values[j]).statistic
            assert not abs(rho) > DEFAULTS["dedupe_rho"] + 1e-9


@pytest.mark.perf
@pytest.mark.slow
def test_gp13_time_and_memory():
    data = make_dataset(40_000, (50, 200), "ACGT", seed=13).data
    tracemalloc.start()
    started = time.perf_counter()
    extract(data)
    seconds = time.perf_counter() - started
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    print(f"GP-13: {seconds:.1f} s, peak {peak / 2 ** 30:.2f} GB")
    assert seconds < 120 and peak < 2 * 2 ** 30
