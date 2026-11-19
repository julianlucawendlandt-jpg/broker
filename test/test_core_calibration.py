"""Calibration of the verdict on a two-sample design with entangled features (CAL-01, CAL-02).

N-06 (test_nulls.py) shows the permutation p of `nulls.run` is exact on multi-position occupancy
data with a single feature. These tests take the whole path, `planner.run` to the T10 label, on
the design where a held-out loss difference is known to need care (Dai, Shen & Pan, "Significance
tests of feature relevance for a black-box learner", arXiv 2103.04985: near the null the
difference degenerates, and a normal-approximation test on it rejects 0.193 at nominal 0.05).
Our p comes from refitting under permutations, not from a normal approximation, so it should
hold its level without their perturbation or second split. See docs/SPEC_CHANGES.md, SC-46.

The design mirrors a two-sample barcoded screen (Sensor-seq): a unit has two positions, the
control and the treated sample (a conditional binomial, so the permutation within a unit is a
sign flip). The features are K designed sites, each with a reference level (no column) and one
to three alternatives, and the sites are correlated by design (most units carry M, the rest M - 1: exactly M for every unit would make
the design rank-deficient even with reference coding). The tested site sits next to the other K - 1 sites, a treated-sample
intercept and a continuous input-ratio covariate in the baseline. Counts are
Dirichlet-multinomial.

Marked `slow` (about 10 minutes): `pytest -m slow test/test_core_calibration.py`.
"""
from __future__ import annotations

import numpy as np
import pytest
from scipy import stats

from core import planner
from core import types as t

LEVELS = (2, 2, 3, 1, 2, 3)          # alternatives per site; the reference level has no column
SITES = tuple(f"s{k + 1}" for k in range(len(LEVELS)))
M = 3                                # alternatives carried by most units ...
P_FEWER = 0.2                        # ... and M - 1 by this share (all M would make the
                                     # alternative columns sum to M x the intercept: rank-deficient)
TESTED = "s2"
U, R, DEPTH, BETA = 400, 3, 400, 60.0
ALPHA = 0.05
N_NULL = 200
N_POWER = 20
# Above this many of N_NULL rejections, P(Binomial(N_NULL, ALPHA) >= k) < 1e-3: a level above
# alpha shows as a failure, an exact one passes 999 times in 1000 (21; N-06 allows 24).
MAX_REJECT = int(stats.binom.ppf(1 - 1e-3, N_NULL, ALPHA))


def site_effects() -> dict[str, np.ndarray]:
    """Fixed effects of the non-tested sites (the same in every dataset): the baseline is real."""
    gen = np.random.default_rng(12345)
    return {s: gen.normal(0.0, 0.5, n) for s, n in zip(SITES, LEVELS, strict=True)}


def two_sample(seed: int, effect: float = 0.0) -> t.ReplicatedCounts:
    """One dataset; `effect` is the tested site's coefficient on its first alternative (0 is
    the null). Draw order: sites, input ratios, then counts of R1, R2, ... per unit."""
    gen = np.random.default_rng(seed)
    codes = np.full((U, len(LEVELS)), -1)
    for u in range(U):
        m = M - int(gen.random() < P_FEWER)
        for k in gen.choice(len(LEVELS), size=m, replace=False):
            codes[u, k] = gen.integers(LEVELS[k])
    ratio = gen.normal(0.0, 1.0, U)
    effects = site_effects()
    eta = -0.5 + 0.8 * ratio
    for k, s in enumerate(SITES):
        coef = np.zeros(LEVELS[k]) if s == TESTED else effects[s]
        if s == TESTED:
            coef[0] = effect
        eta = eta + np.where(codes[:, k] >= 0, coef[np.clip(codes[:, k], 0, None)], 0.0)
    p = np.column_stack([np.ones(U), np.exp(eta)])
    p /= p.sum(axis=1, keepdims=True)
    reps = [f"R{r + 1}" for r in range(R)]
    counts: dict = {(r, "main"): [] for r in reps}
    for u in range(U):
        for r in reps:
            q = gen.dirichlet(BETA * p[u])
            counts[(r, "main")].append(gen.multinomial(gen.poisson(DEPTH), q))
    sites = {s: t.Feature("CATEGORICAL", tuple(np.array([-1, c]) for c in codes[:, k]),
                          levels=LEVELS[k])
             for k, s in enumerate(SITES)}
    covariates = {"treated": t.Feature("BINARY", tuple([0, 1] for _ in range(U))),
                  "ratio": t.Feature("CONTINUOUS", tuple(np.array([0.0, x]) for x in ratio)),
                  **{s: f for s, f in sites.items() if s != TESTED}}
    return t.ReplicatedCounts(
        replicates=[t.Replicate(id=r) for r in reps],
        units=[t.Unit(id=f"u{u:04d}", group=f"g{u:04d}", length=2) for u in range(U)],
        counts=counts, covariates=covariates, hypotheses={TESTED: sites[TESTED]},
        provenance={"source": "test:two_sample", "seed": seed})


def spec(seed: int) -> t.AnalysisSpec:
    """The tested site against the treated intercept, the ratio and the other sites."""
    return t.AnalysisSpec(
        hypotheses=(TESTED,),
        baseline_covariates=("treated", "ratio", *(s for s in SITES if s != TESTED)),
        strata=None, alpha=ALPHA, n_folds=5, bin_widths=(1,), depth_fractions=(1.0,),
        n_perm=19, n_boot=20, n_sim=4, seed=seed,
        design_space={"replicates": (R,), "depth_multipliers": (1,), "channels": ()})


def verdict(seed: int, effect: float = 0.0) -> tuple[float, str]:
    """(p of T5, label of T10) of one dataset."""
    rs = planner.run(two_sample(seed, effect), spec(seed))
    return rs.outcomes[("T5", TESTED)].value.p, rs.outcomes[("T10", TESTED)].value.label


def test_two_sample_design_is_entangled_and_full_rank():
    """The premise of CAL-01: the sites are correlated (a unit carries M or M - 1 alternatives),
    yet the baseline plus the tested site has full column rank (reference coding)."""
    ds = two_sample(0)
    feats = {**ds.covariates, **ds.hypotheses}
    cols = [np.ones(U), np.array([v[1] for v in feats["ratio"].values])]
    for s in SITES:
        x = np.array([v[1] for v in feats[s].values])
        cols += [(x == level).astype(float) for level in range(feats[s].levels)]
    X = np.column_stack(cols)
    assert np.linalg.matrix_rank(X) == X.shape[1]
    carried = np.column_stack([np.array([v[1] for v in feats[s].values]) >= 0 for s in SITES])
    assert set(carried.sum(axis=1)) == {M - 1, M}
    assert np.corrcoef(carried, rowvar=False)[0, 1] < -0.1    # carrying one site displaces others


@pytest.mark.slow
def test_cal01_null_holds_the_level():
    """No effect at the tested site: p <= alpha, and the label RECOVERABLE, each in at most
    MAX_REJECT of N_NULL datasets."""
    results = [verdict(seed) for seed in range(N_NULL)]
    rejected = sum(p <= ALPHA for p, _ in results)
    recovered = sum(label == "RECOVERABLE" for _, label in results)
    assert rejected <= MAX_REJECT, f"p <= {ALPHA} in {rejected} of {N_NULL} null datasets"
    assert recovered <= MAX_REJECT, f"RECOVERABLE in {recovered} of {N_NULL} null datasets"


@pytest.mark.slow
def test_cal02_planted_effect_is_recovered():
    """Positive control, so that CAL-01 cannot pass by never rejecting: an effect of 1.0 on the
    tested site's first alternative is RECOVERABLE in at least 80 % of datasets."""
    labels = [verdict(10_000 + seed, effect=1.0)[1] for seed in range(N_POWER)]
    recovered = labels.count("RECOVERABLE")
    assert recovered >= 0.8 * N_POWER, f"RECOVERABLE in {recovered} of {N_POWER}: {labels}"
