"""Learned artifacts, unit sets and the exclusion rule: discovery spec LA-01 .. LA-10,
UN-01 .. UN-03, SR-01 .. SR-05 (docs/DISCOVERY_SPEC_CHANGES.md)."""
from __future__ import annotations

import itertools

import numpy as np
import pytest

from data.adapters.utils import learned as L
from data.adapters.utils.unitset import UnitSet, read_units, unit_id64, unit_ids64, write_units

KMER = {"kind": "kmer_set", "schema": 1, "k": 5, "kmers": ["CTGAC"], "mode": "count"}
PWM = {"kind": "pwm", "schema": 1, "alphabet": "ACGT", "log_odds": [[1.0, 0, 0, -1.0]] * 8,
       "aggregate": "max"}
SHAPELET = {"kind": "shapelet", "schema": 1, "encoding": "onehot", "dilation": 2,
            "values": [[0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]], "aggregate": "min_dist"}


def score(artifact, *seqs):
    return L.score_artifact(artifact, list(seqs)).tolist()


# --- LA: artifacts ------------------------------------------------------------------------------

def test_la01_kmer_count_overlapping():
    assert score(KMER, "ACTGACTGAC") == [2.0]
    assert score({**KMER, "kmers": ["AAAAA"]}, "AAAAAAA") == [3.0]


def test_la02_kmer_presence_and_lower_case():
    assert score({**KMER, "mode": "presence"}, "ACTGACTGAC", "actgac", "AAAAAAA") == [1, 1, 0]


def test_la03_kmer_density_and_unknown_bases():
    assert score({**KMER, "mode": "density"}, "ACTGACTGAC") == [2 / 6]
    assert score(KMER, "ACTGNCTGAC") == [1.0]           # no k-mer spans the unknown base


def test_la04_pattern_longer_than_the_window_is_nan():
    assert np.isnan(score(PWM, "AAAAAA")).all()
    assert np.isnan(score(KMER, "ACTG")).all()
    assert np.isnan(score({**SHAPELET, "values": SHAPELET["values"] * 3}, "A" * 15)).all()


def test_la05_pwm_max_and_count_above():
    assert score(PWM, "AAAAAAAA", "AAAAAAAT", "TTTTTTTTTT", "AAAAAAAN") == [8, 6, -8, 7]
    count = {**PWM, "aggregate": "count_above", "threshold": 6.0}
    assert score(count, "AAAAAAAAAT") == [3.0]           # placements scoring 8, 8, 6


def test_la06_shapelet_distance_with_dilation():
    assert score(SHAPELET, "CAGATA") == [0.0]            # C.G.T at offsets 0, 2, 4
    assert score(SHAPELET, "AAAAA") == [pytest.approx(np.sqrt(6))]
    below = {**SHAPELET, "aggregate": "count_below", "threshold": 1.0}
    assert score(below, "CAGATACAGAT") == [2.0]


def test_la07_windows_anchor_at_start_or_end():
    first = {**KMER, "window": {"anchor": "start", "start": 0, "end": 7}}
    last = {**KMER, "window": {"anchor": "end", "start": -5, "end": None}}
    assert score(first, "CTGACAAACTGAC") == [1.0]
    assert score(last, "CTGACAAACTGAC") == [1.0]
    assert score(last, "CTGACAAACTGAA") == [0.0]
    assert np.isnan(score(first, "ACT")).all()
    assert L.window_of("ABCDEFGH", {"anchor": "end", "start": -4, "end": -1}) == "EFG"


@pytest.mark.parametrize("artifact, problem", [
    ({"kind": "rule"}, "kind"),
    ({**KMER, "k": 2, "kmers": ["AC"]}, "k"),
    ({**KMER, "kmers": ["CTGAX"]}, "kmers"),
    ({**KMER, "kmers": ["CTGAC", "CTGAC"]}, "repeated"),
    ({**KMER, "mode": "sum"}, "mode"),
    ({**KMER, "code": "import os"}, "unknown key"),
    ({**KMER, "schema": 2}, "schema"),
    ({**PWM, "log_odds": [[1.0, 0, 0]] * 8}, "log_odds"),
    ({**PWM, "log_odds": [[float("inf"), 0, 0, 0]] * 8}, "finite"),
    ({**PWM, "aggregate": "count_above"}, "threshold"),
    ({**PWM, "alphabet": "ACGU"}, "alphabet"),
    ({**SHAPELET, "dilation": 9}, "dilation"),
    ({**SHAPELET, "values": SHAPELET["values"] * 22, "dilation": 4}, "dilation"),
    ({**KMER, "window": {"anchor": "end", "start": 3, "end": None}}, "window"),
])
def test_la08_invalid_artifacts_are_reported(artifact, problem):
    problems = L.validate_artifact(artifact)
    assert problems and any(problem in p for p in problems), problems


def test_la09_kmer_set_limits():
    kmers = ["".join(p) for p in itertools.islice(itertools.product("ACGT", repeat=7), 4097)]
    assert L.validate_artifact({**KMER, "k": 7, "kmers": kmers})
    assert L.validate_artifact({**KMER, "k": 7, "kmers": kmers[:4096]}) == []
    assert L.validate_artifact(KMER) == L.validate_artifact(PWM) == []
    assert L.validate_artifact(SHAPELET) == []


def test_la10_scoring_is_deterministic():
    rng = np.random.default_rng(1)
    seqs = ["".join(rng.choice(list("ACGTN"), size=n)) for n in rng.integers(1, 60, 300)]
    for artifact in (KMER, PWM, SHAPELET):
        a, b = L.score_artifact(artifact, seqs), L.score_artifact(artifact, seqs)
        assert np.array_equal(a, b, equal_nan=True)
        assert a.dtype == np.float64


# --- UN: unit sets ------------------------------------------------------------------------------

def test_un01_unit_id64_is_pinned():
    assert format(unit_id64("u1"), "016x") == "92994d683f4e6ad5"
    assert unit_ids64(["u1", "u2"]).dtype == np.uint64


def test_un02_unit_set_file_round_trip(tmp_path):
    units = UnitSet(unit_ids64([f"u{k}" for k in range(1000)]))
    write_units(str(tmp_path / "units.u64"), units)
    assert (tmp_path / "units.u64").stat().st_size == 8000
    assert np.array_equal(read_units(str(tmp_path / "units.u64")).ids, units.ids)
    with pytest.raises(ValueError):
        UnitSet.from_bytes(b"\x00" * 7)
    with pytest.raises(ValueError):
        UnitSet.from_bytes(units.to_bytes()[8:16] + units.to_bytes()[:8])


def test_un03_membership_matches_a_python_set():
    rng = np.random.default_rng(3)
    members = rng.integers(0, 2 ** 63, 50_000, dtype=np.uint64)
    probe = np.concatenate([members[:50_000:2], rng.integers(0, 2 ** 63, 50_000,
                                                             dtype=np.uint64)])
    member_set = set(members.tolist())
    expected = np.array([int(x) in member_set for x in probe])
    assert np.array_equal(UnitSet(members).contains(probe), expected)
    assert not UnitSet([]).contains(probe).any()


# --- SR: the exclusion rule ---------------------------------------------------------------------

def feature(*, blind=False, artifact=KMER):
    return L.LearnedFeature(feature="disc_kmer_ctgac", run_id="r_000000000001",
                            canonical_key="kmer:CTGAC", label="k-mer CTGAC", status="STRONG",
                            strength=0.9,
                            outcome_blind=blind, artifact=artifact)


SEQS = ["ACTGACTGAC", "CTGAC", "AC"]
IDS = unit_ids64(["u1", "u2", "u3"])


def test_sr01_training_units_get_nan_used_for_discovery():
    values, reasons = L.score_feature(feature(), SEQS, IDS, UnitSet(IDS[:1]))
    assert np.isnan(values[0]) and reasons[0] == L.USED_FOR_DISCOVERY


def test_sr02_other_units_get_the_artifact_value():
    values, reasons = L.score_feature(feature(), SEQS, IDS, UnitSet(IDS[:1]))
    assert values[1] == 1.0 and reasons[1] is None


def test_sr03_outcome_blind_runs_score_every_unit():
    values, reasons = L.score_feature(feature(blind=True), SEQS, IDS, UnitSet(IDS))
    assert values[:2].tolist() == [2.0, 1.0] and list(reasons[:2]) == [None, None]


def test_sr04_short_windows_get_seq_too_short():
    values, reasons = L.score_feature(feature(), SEQS, IDS, UnitSet([]))
    assert np.isnan(values[2]) and reasons[2] == L.SEQ_TOO_SHORT


def test_sr05_vectorised_equals_a_per_unit_loop():
    rng = np.random.default_rng(5)
    n = 100_000
    text = "".join(rng.choice(list("ACGT"), size=12 * n))
    seqs = [text[12 * k:12 * k + int(m)] for k, m in enumerate(rng.integers(3, 13, n))]
    ids = unit_ids64([f"u{k}" for k in range(n)])
    training = UnitSet(ids[rng.random(n) < 0.3])
    values, reasons = L.score_feature(feature(), seqs, ids, training)
    held = set(training.ids.tolist())
    for k, seq in enumerate(seqs):
        if int(ids[k]) in held:
            assert np.isnan(values[k]) and reasons[k] == L.USED_FOR_DISCOVERY
        elif len(seq) < 5:
            assert np.isnan(values[k]) and reasons[k] == L.SEQ_TOO_SHORT
        else:
            hits = sum(seq.startswith("CTGAC", i) for i in range(len(seq) - 4))
            assert values[k] == hits and reasons[k] is None


def test_learned_file_round_trip_and_problems():
    data = feature().to_data()
    parsed, problems = L.parse_learned(data)
    assert problems == [] and parsed == feature()
    _, problems = L.parse_learned({**data, "status": "MAYBE", "run_id": "x"})
    assert any("status" in p for p in problems) and any("run_id" in p for p in problems)
