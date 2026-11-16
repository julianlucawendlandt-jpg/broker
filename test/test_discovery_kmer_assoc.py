"""The discovery module kmer_assoc: discovery modules spec 6.3, KA-01 .. KA-15 (deviations in
docs/DISCOVERY_MODULES_SPEC_CHANGES.md). Data from discovery_synth: 10,000 units of 50 .. 200
symbols, two replicates, six bins; the recovery tests are statistical and marked slow, the
contract tests run on 2,000 units."""
from __future__ import annotations

import dataclasses
import re
import time
import tracemalloc

import numpy as np
import pytest
from discovery_synth import Effect, Plant, make_dataset
from scipy import stats

from data.adapters.utils.discovery import (Budget, BudgetExceeded, info_problems,
                                           params_problems, schema_problems)
from data.adapters.utils.learned import CANONICAL_KEY, score_artifact, validate_artifact
from data.adapters.utils.unitset import unit_ids64
from data.discovery.kmer_assoc import DEFAULTS, KmerAssocModule, Scored
from data.discovery.objectives import cross_rep_gain

N = 10_000
LETTERS = "ABCDEFGHIJKLMNOPQRST"
KEY = re.compile(r"kmer:(?P<kmer>\S+)@(?P<window>all|start\[\d+,\d+\]|end\[-\d+,-?\d+\])"
                 r"#(?P<aggregate>presence|count)\Z")


def extract(data, seed=0, budget=None, **params):
    return KmerAssocModule().extract(data, {**DEFAULTS, **params}, budget or Budget(),
                                     np.random.default_rng(seed))


def planted(motif: str, n: int = N, *, delta: float = 1.0, alphabet: str = "ACGT",
            n_replicates: int = 2, seed: int = 1):
    return make_dataset(n, (50, 200), alphabet, plant=[Plant(motif, 0.1)], seed=seed,
                        n_replicates=n_replicates,
                        effects=[Effect(lambda s: motif in s, delta)]).data


def pattern(candidate) -> str:
    return candidate.artifact["kmers"][0]


@pytest.fixture(scope="module")
def ka02():
    data = planted("CTGACG")
    return data, extract(data)


@pytest.fixture(scope="module")
def small():
    return planted("CTGACG", 2000)


def explicit_gain(data, artifact, aggregate):
    """cross_rep_gain on the groups the artifact's values give (-1 without a value)."""
    values = score_artifact(artifact, data.sequences, data.alphabet)
    groups = np.where(np.isnan(values), -1, np.minimum(np.nan_to_num(values), 3)).astype(int)
    if aggregate == "presence":
        groups = np.where(groups > 0, 1, groups)
    return cross_rep_gain(data.counts, groups,
                          unit_ids=unit_ids64(data.unit_keys.tolist())).gain_per_read


# --- Contract ----------------------------------------------------------------------------------

def test_ka01_info_and_defaults_are_valid():
    info = KmerAssocModule().info
    assert info_problems(info) == [] and schema_problems(info.params_schema) == []
    assert params_problems(info.params_schema, info.defaults) == []
    assert (info.name, info.version, info.uses_profiles) == ("kmer_assoc", "0.1.0", True)
    assert info.artifact_kinds == {"kmer_set"} and 1 <= len(info.score_description) <= 120


def test_ka07_profiles_are_required(small):
    with pytest.raises(ValueError):
        extract(dataclasses.replace(small, counts=None))


def test_ka10_scores_equal_the_explicit_gain(small):
    params = {**DEFAULTS, "window_len": 40, "min_support": 20}
    scored = Scored(small, params, Budget())
    rng = np.random.default_rng(10)
    for j in rng.choice(len(scored.tested), 100, replace=False):
        t = scored.tested[j]
        artifact = scored.candidate(t, small.alphabet).artifact
        assert t.score == pytest.approx(explicit_gain(small, artifact, artifact["mode"]),
                                        abs=1e-9)


def test_ka11_keys_artifacts_and_values(small):
    params = {**DEFAULTS, "window_len": 40, "min_support": 20}
    scored = Scored(small, params, Budget())
    found = extract(small, min_support=20, window_len=40)
    by_key = {t.key: t for t in scored.tested}
    assert found.candidates
    for c in found.candidates:
        m = KEY.match(c.canonical_key)
        assert m and CANONICAL_KEY.match(c.canonical_key)
        assert (m["kmer"], m["aggregate"]) == (pattern(c), c.artifact["mode"])
        assert validate_artifact(dict(c.artifact), small.alphabet) == []
        values = score_artifact(c.artifact, small.sequences, small.alphabet)
        assert np.array_equal(values, scored.values(by_key[c.canonical_key]), equal_nan=True)
        assert c.support == int(np.nansum(values > 0)) and len(c.label) <= 80


class Counting(Budget):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.calls = 0

    def check(self):
        self.calls += 1
        super().check()


def test_ka12_budget(small):
    assert len(extract(small, min_support=20, budget=Budget(max_candidates=5)).candidates) == 5
    budget = Counting()
    found = extract(small, budget=budget, min_support=20, window_len=50, k_min=3, k_max=4)
    windows, ks = found.diagnostics["n_windows"], 2
    assert budget.calls >= windows * ks
    with pytest.raises(BudgetExceeded):
        extract(small, budget=Budget(max_seconds=0.0, started=time.monotonic() - 1))


def test_ka14_units_shorter_than_a_window_are_left_out(small):
    params = {**DEFAULTS, "window_len": 100, "min_support": 20}
    scored = Scored(small, params, Budget())
    lengths = np.array([len(s) for s in small.sequences])
    labels = {w.label for w in scored.windows}
    assert {"start[100,200]", "end[-200,-100]"} <= labels
    far = [t for t in scored.tested if "start[100,200]" in t.key]
    assert far
    values = scored.values(far[0])
    assert np.isnan(values[lengths < 103]).all() and not np.isnan(values[lengths >= 106]).any()


# --- Recovery (statistical) --------------------------------------------------------------------

@pytest.mark.slow
def test_ka02_a_planted_kmer_is_top(ka02):
    assert pattern(ka02[1].candidates[0]) == "CTGACG"


@pytest.mark.slow
def test_ka03_the_window_with_the_effect_wins():
    motif = "CTGACG"
    data = make_dataset(N, (50, 200), "ACGT", seed=3,
                        plant=[Plant(motif, 0.2, ("start", 0, 20)), Plant(motif, 0.2,
                                                                          ("end", 0, 20))],
                        effects=[Effect(lambda s: motif in s[:20], 1.0)]).data
    top = extract(data, window_len=25).candidates[0]
    window = top.artifact.get("window")
    assert window is not None and window["anchor"] == "start" and window["end"] <= 50


@pytest.mark.slow
@pytest.mark.parametrize("seed", range(1, 6))
def test_ka04_no_effect_no_score(seed):
    data = make_dataset(N, (50, 200), "ACGT", seed=seed).data
    assert all(c.score < 0.002 for c in extract(data).candidates)


@pytest.mark.slow
def test_ka05_min_support_filters_rare_patterns():
    """An 8-mer, so that chance copies (about 19 units) stay below the support filter."""
    motif = "CTGACGTA"
    out = make_dataset(N, (50, 200), "ACGT", seed=5, plant=[Plant(motif, 0.005)],
                       effects=[Effect(lambda s: motif in s, 3.0)])
    assert out.planted[motif].sum() == 50
    assert all(pattern(c) != motif for c in extract(out.data, k_min=8, k_max=8).candidates)
    top = extract(out.data, k_min=8, k_max=8, min_support=20).candidates[0]
    assert pattern(top) == motif


@pytest.mark.slow
def test_ka06_any_alphabet():
    data = planted("QDKAT", alphabet=LETTERS)
    top = extract(data).candidates[0]
    assert pattern(top) == "QDKAT"
    assert validate_artifact(dict(top.artifact), LETTERS) == []


@pytest.mark.slow
def test_ka08_deterministic(ka02):
    data, first = ka02
    again = extract(data)
    assert again.candidates == first.candidates
    assert {**again.diagnostics, "seconds": 0} == {**first.diagnostics, "seconds": 0}
    assert [c.canonical_key for c in extract(data, seed=99).candidates[:10]] == [
        c.canonical_key for c in first.candidates[:10]]


@pytest.mark.slow
def test_ka09_returned_candidates_are_not_redundant(ka02):
    data, found = ka02
    values = [score_artifact(c.artifact, data.sequences) for c in found.candidates]
    for i in range(len(values)):
        for j in range(i):
            both = ~np.isnan(values[i]) & ~np.isnan(values[j])
            rho = stats.spearmanr(values[i][both], values[j][both]).statistic
            assert not abs(rho) > DEFAULTS["dedupe_rho"] + 1e-9


@pytest.mark.slow
def test_ka13_one_replicate():
    data = planted("CTGACG", n_replicates=1)
    found = extract(data)
    assert found.diagnostics["cross_replicate"] == 0
    assert pattern(found.candidates[0]) == "CTGACG"


@pytest.mark.perf
@pytest.mark.slow
def test_ka15_time_and_memory():
    data = make_dataset(40_000, (50, 200), "ACGT", seed=15).data
    tracemalloc.start()
    started = time.perf_counter()
    extract(data, window_len=25, anchors="both")
    seconds = time.perf_counter() - started
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    print(f"KA-15: {seconds:.1f} s, peak {peak / 2 ** 30:.2f} GB")
    assert seconds < 60 and peak < 2 * 2 ** 30
