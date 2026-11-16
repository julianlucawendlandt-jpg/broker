"""Learned artifacts, unit sets and the exclusion rule: discovery spec LA-01 .. LA-10,
UN-01 .. UN-03, SR-01 .. SR-05 (docs/DISCOVERY_SPEC_CHANGES.md); the gapped_pair kind and other
alphabets, discovery modules spec LA-11 .. LA-18 (docs/DISCOVERY_MODULES_SPEC_CHANGES.md)."""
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
PAIR = {"kind": "gapped_pair", "schema": 1, "a": "AT", "b": "GC", "gap_min": 0, "gap_max": 3,
        "modulus": None, "residue": None, "aggregate": "count"}
LETTERS = "ABCDEFGHIJKLMNOPQRST"


def score(artifact, *seqs, alphabet=L.ALPHABET):
    return L.score_artifact(artifact, list(seqs), alphabet).tolist()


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
    ({**KMER, "k": 13, "kmers": ["A" * 13]}, "k"),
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
    assert L.validate_artifact({**KMER, "k": 1, "kmers": ["A"]}) == []


def test_la10_scoring_is_deterministic():
    rng = np.random.default_rng(1)
    seqs = ["".join(rng.choice(list("ACGTN"), size=n)) for n in rng.integers(1, 60, 300)]
    for artifact in (KMER, PWM, SHAPELET):
        a, b = L.score_artifact(artifact, seqs), L.score_artifact(artifact, seqs)
        assert np.array_equal(a, b, equal_nan=True)
        assert a.dtype == np.float64


# --- LA-11 .. LA-18: gapped pairs and other alphabets (discovery modules spec 5.2) -------------

def test_la11_a_pair_counts_occurrences_of_a_followed_by_b():
    assert score(PAIR, "ATTTGC") == [1.0]
    assert score({**PAIR, "aggregate": "presence"}, "ATTTGC") == [1.0]


def test_la12_a_modulus_constrains_the_gap():
    assert score({**PAIR, "modulus": 3, "residue": 2}, "ATTTGC") == [1.0]
    assert score({**PAIR, "modulus": 3, "residue": 0}, "ATTTGC") == [0.0]


def test_la13_every_occurrence_of_a_counts_once():
    assert score(PAIR, "ATATGC") == [2.0]               # gaps 2 and 0
    assert score({**PAIR, "gap_min": 1}, "ATATGC") == [1.0]


def test_la14_b_before_a_does_not_count():
    assert score(PAIR, "GCAT") == [0.0]


def test_la15_both_patterns_lie_inside_the_window():
    wide = {**PAIR, "gap_max": 6}
    assert score(wide, "ATCCCCATGC") == [2.0]
    last = {**wide, "window": {"anchor": "end", "start": -4, "end": None}}
    assert score(last, "ATCCCCATGC") == [1.0]


@pytest.mark.parametrize("change, problem", [
    ({"residue": 1}, "modulus"),
    ({"gap_min": 4}, "gap_min"),
    ({"a": "AX"}, ".a"),
    ({"a": "A" * 13}, ".a"),
    ({"modulus": 13, "residue": 0}, "modulus"),
    ({"gap_max": 1001}, "gap_max"),
    ({"aggregate": "max"}, "aggregate"),
])
def test_la16_invalid_pairs_are_reported(change, problem):
    problems = L.validate_artifact({**PAIR, **change})
    assert problems and any(problem in p for p in problems), problems
    data = {"schema": 2, "feature": "f", "run_id": "r_0123456789ab", "canonical_key": "k",
            "label": "", "status": "STRONG", "strength": 1.0, "outcome_blind": False,
            "artifact": {**PAIR, **change}}
    assert L.parse_learned(data)[0] is None
    assert L.parse_learned({**data, "artifact": PAIR})[1] == []


def test_la17_a_window_shorter_than_the_pair_is_nan():
    short = {**PAIR, "a": "A", "b": "C", "gap_min": 2,
             "window": {"anchor": "start", "start": 0, "end": 3}}
    values, reasons = L.score_feature(
        L.LearnedFeature(feature="f", run_id="r_0123456789ab", canonical_key="k", label="",
                         status="STRONG", strength=1.0, outcome_blind=True, artifact=short),
        ["AAC", "AAAC"], np.array([1, 2], dtype=np.uint64), UnitSet(np.zeros(0, np.uint64)))
    assert np.isnan(values).all() and list(reasons) == [L.SEQ_TOO_SHORT] * 2


def naive_pair(artifact, seq):
    """The gapped_pair value of one sequence, by definition (LA-18's reference)."""
    w = L.window_of(seq, artifact.get("window"))
    a, b = artifact["a"], artifact["b"]
    if len(w) < L.pattern_span(artifact):
        return np.nan
    hits = 0
    for i in range(len(w) - len(a) + 1):
        if w[i:i + len(a)] != a:
            continue
        for gap in range(artifact["gap_min"], artifact["gap_max"] + 1):
            j = i + len(a) + gap
            if (w[j:j + len(b)] == b and (artifact["modulus"] is None
                                          or gap % artifact["modulus"] == artifact["residue"])):
                hits += 1
                break
    return float(hits > 0) if artifact["aggregate"] == "presence" else float(hits)


def random_pair(rng, alphabet):
    gap_min = int(rng.integers(0, 6))
    modulus = int(rng.integers(2, 5)) if rng.random() < 0.4 else None
    artifact = {"kind": "gapped_pair", "schema": 1,
                "a": "".join(rng.choice(list(alphabet), int(rng.integers(1, 3)))),
                "b": "".join(rng.choice(list(alphabet), int(rng.integers(1, 3)))),
                "gap_min": gap_min, "gap_max": gap_min + int(rng.integers(0, 12)),
                "modulus": modulus,
                "residue": None if modulus is None else int(rng.integers(0, modulus)),
                "aggregate": str(rng.choice(["presence", "count"]))}
    if rng.random() < 0.3:
        artifact["window"] = {"anchor": "end", "start": -int(rng.integers(5, 40)), "end": None}
    return artifact


@pytest.mark.parametrize("alphabet", ["ACGT", "XY"])
def test_la18_the_vectorised_pair_scorer_equals_the_definition(alphabet):
    rng = np.random.default_rng(18)
    seqs = ["".join(rng.choice(list(alphabet), int(n))) for n in rng.integers(0, 60, 1000)]
    for _ in range(50):
        artifact = random_pair(rng, alphabet)
        assert L.validate_artifact(artifact, alphabet) == []
        expected = [naive_pair(artifact, s) for s in seqs]
        assert np.array_equal(L.score_artifact(artifact, seqs, alphabet), expected,
                              equal_nan=True)


def test_any_alphabet_scores_like_acgt():
    """A 20-letter alphabet scores k-mers as ACGT does, case-insensitively when the alphabet
    has no lower case, and other characters are unknown symbols."""
    kmer = {**KMER, "k": 3, "kmers": ["QDK"]}
    assert L.validate_artifact(kmer) and L.validate_artifact(kmer, LETTERS) == []
    assert score(kmer, "AQDKQDKZ", "qdk", "QD?K", alphabet=LETTERS) == [2.0, 1.0, 0.0]
    assert L.encode("aAz", "aA").tolist() == [0, 1, 2]
    assert L.alphabet_problems(LETTERS) == []
    assert L.alphabet_problems("AAB") and L.alphabet_problems("A C")
    assert L.alphabet_problems("") and L.alphabet_problems("".join(map(chr, range(33, 66))))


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
