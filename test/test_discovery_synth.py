"""The synthetic discovery data of discovery modules spec section 3: SY-01 .. SY-07."""
from __future__ import annotations

import re

import numpy as np
from discovery_synth import Effect, Plant, make_dataset

from data.discovery.testing import mean_bin_index

N = 10_000


def test_sy01_same_arguments_give_identical_data():
    a, b = (make_dataset(500, (50, 200), "ACGT", plant=[Plant("CTGAC", 0.1)], seed=3)
            for _ in range(2))
    assert a.data.sequences == b.data.sequences
    assert np.array_equal(a.data.counts, b.data.counts)
    assert np.array_equal(a.planted["CTGAC"], b.planted["CTGAC"])


def test_sy02_plants_reach_their_share():
    out = make_dataset(N, (50, 200), "ACGT", plant=[Plant("CTGAC", 0.1)], seed=1)
    planted = out.planted["CTGAC"]
    assert 900 <= planted.sum() <= 1100
    assert all("CTGAC" in s for s in np.array(out.data.sequences)[planted])


def test_sy03_a_position_bounds_every_copy():
    out = make_dataset(2000, (50, 200), "ACGT", plant=[Plant("CTGAC", 0.5, ("start", 0, 30))],
                       seed=2)
    # a chance copy may precede the planted one, so look for one inside the bound
    assert all("CTGAC" in s[:30] for s in np.array(out.data.sequences)[out.planted["CTGAC"]])
    end = make_dataset(2000, (50, 200), "ACGT", plant=[Plant("CTGAC", 0.5, ("end", 0, 20))],
                       seed=2)
    assert all("CTGAC" in s[-20:] for s in np.array(end.data.sequences)[end.planted["CTGAC"]])


def test_sy04_an_effect_shifts_reads_toward_the_last_bin():
    out = make_dataset(N, (50, 200), "ACGT", plant=[Plant("CTGAC", 0.1)], seed=4,
                       effects=[Effect(lambda s: "CTGAC" in s, 1.0)])
    y = mean_bin_index(out.data.counts)
    assert out.affected.sum() >= out.planted["CTGAC"].sum()
    assert y[out.affected].mean() - y[~out.affected].mean() >= 0.5


def test_sy05_without_effects_halves_agree():
    out = make_dataset(N, (50, 200), "ACGT", seed=5)
    y = mean_bin_index(out.data.counts)
    half = np.random.default_rng(0).permutation(N) < N // 2
    assert abs(y[half].mean() - y[~half].mean()) <= 0.05
    assert not out.affected.any()


def test_sy06_any_alphabet():
    alphabet = "ABCDEFGHIJKLMNOPQRST"
    out = make_dataset(1000, (50, 200), alphabet, plant=[Plant("QDKAT", 0.1)], seed=6)
    assert set("".join(out.data.sequences)) == set(alphabet)
    assert out.data.alphabet == alphabet
    assert all(50 <= len(s) <= 200 for s in out.data.sequences)


def test_sy07_dots_are_random_symbols():
    out = make_dataset(2000, (50, 200), "ACGT", plant=[Plant("AC...GT", 0.1)], seed=7)
    seqs = np.array(out.data.sequences)
    assert all(re.search("AC[ACGT]{3}GT", s) for s in seqs[out.planted["AC...GT"]])
    assert not any("." in s for s in seqs)
