"""The decision statistic and the study-level tests (SPEC 5.1, 5.4). Pure functions of arrays and
a generator."""
from __future__ import annotations

import math
from collections.abc import Callable

import numpy as np
from scipy import stats as sps

from .framework import percentile_interval


def gains(loss_x: np.ndarray, loss_y: np.ndarray) -> np.ndarray:
    """g_s = mean over the shard of (loss_Y - loss_X), one value per row (seed)."""
    lx, ly = np.atleast_2d(np.asarray(loss_x, np.float64)), np.atleast_2d(
        np.asarray(loss_y, np.float64))
    if lx.shape != ly.shape:
        raise ValueError(f"loss shapes differ: {lx.shape} and {ly.shape}")
    return (ly - lx).mean(axis=1)


def t_test(g: np.ndarray) -> tuple[float, float, float, float]:
    """(gbar, sd, t, p) of the one-sided test of mu <= 0 against mu > 0, as
    scipy.stats.ttest_1samp(g, 0, alternative="greater"). sd = 0: p = 0 if gbar > 0, else 1.
    S < 2: sd, t and p are NaN (no test)."""
    g = np.asarray(g, dtype=np.float64)
    S = len(g)
    if S == 0:
        return (math.nan, math.nan, math.nan, math.nan)
    gbar = float(g.mean())
    if S < 2:
        return (gbar, math.nan, math.nan, math.nan)
    sd = float(g.std(ddof=1))
    if sd == 0.0:
        t = math.copysign(math.inf, gbar) if gbar != 0 else math.nan
        return (gbar, 0.0, t, 0.0 if gbar > 0 else 1.0)
    t = gbar * math.sqrt(S) / sd
    return (gbar, sd, t, float(sps.t.sf(t, S - 1)))


def power_t(delta: float, S: int, sd: float, alpha: float) -> float:
    """Noncentral-t power of the one-sided level-alpha t test at effect delta with S seeds:
    1 - F_nct(t_{1-alpha, S-1}; S-1, delta sqrt(S) / sd). sd = 0: 1 for delta > 0 (SPEC 5.1),
    0 otherwise (without spread gbar = delta <= 0 and the test never rejects). NaN when S < 2
    or sd is NaN."""
    if S < 2 or not math.isfinite(sd):
        return math.nan
    if sd == 0.0:
        return 1.0 if delta > 0 else 0.0
    df = S - 1
    crit = sps.t.ppf(1.0 - alpha, df)
    return float(sps.nct.sf(crit, df, delta * math.sqrt(S) / sd))


def ucb(g: np.ndarray, alpha: float) -> float:
    """Upper confidence bound gbar + t_{1-alpha, S-1} sd / sqrt(S) (gbar when sd = 0)."""
    gbar, sd, _, _ = t_test(g)
    S = len(g)
    if S < 2:
        return math.nan
    if sd == 0.0:
        return gbar
    return gbar + float(sps.t.ppf(1.0 - alpha, S - 1)) * sd / math.sqrt(S)


def p_ni(g: np.ndarray, delta_star: float) -> float:
    """p value of H0: mu >= delta_star, F_t((gbar - delta_star) sqrt(S) / sd; S-1), so that
    p_ni <= alpha exactly when ucb(g, alpha) <= delta_star. sd = 0: 0 if gbar <= delta_star,
    else 1."""
    gbar, sd, _, _ = t_test(g)
    S = len(g)
    if S < 2:
        return math.nan
    if sd == 0.0:
        return 0.0 if gbar <= delta_star else 1.0
    return float(sps.t.cdf((gbar - delta_star) * math.sqrt(S) / sd, S - 1))


def _subset_sums(v: np.ndarray) -> np.ndarray:
    sums = np.zeros(1)
    for x in v:
        sums = np.concatenate([sums + x, sums - x])
    return sums


def p_flip(g: np.ndarray) -> float:
    """Exact one-sided sign-flip p value: the share of all 2^S sign vectors e with
    mean(e g) >= mean(g). Enumerated exactly by meeting in the middle (S <= 20 in the study;
    exact for any S, memory 2^(S/2)). NaN when S < 2."""
    g = np.asarray(g, dtype=np.float64)
    S = len(g)
    if S < 2:
        return math.nan
    total = float(g.sum())
    tol = 1e-10 * float(np.abs(g).sum())
    h = S // 2
    a, b = _subset_sums(g[:h]), np.sort(_subset_sums(g[h:]))
    # count pairs with a_i + b_j >= total - tol
    need = total - tol - a
    count = int((len(b) - np.searchsorted(b, need, side="left")).sum())
    return count / float(2 ** S)


def sign_flip(d: np.ndarray, n_flip: int, gen: np.random.Generator,
              alternative: str = "two-sided") -> float:
    """Randomisation p value of T = sum(d) from n_flip random sign vectors:
    (1 + #{T* extreme}) / (n_flip + 1). two-sided: |T*| >= |T|; greater: T* >= T;
    less: T* <= T."""
    d = np.asarray(d, dtype=np.float64)
    if alternative not in ("two-sided", "greater", "less"):
        raise ValueError(f"alternative {alternative!r}")
    if len(d) == 0:
        return math.nan
    signs = np.where(gen.random((n_flip, len(d))) < 0.5, -1.0, 1.0)
    T = float(d.sum())
    Ts = signs @ d
    tol = 1e-12 * max(1.0, float(np.abs(d).sum()))
    if alternative == "two-sided":
        count = int((np.abs(Ts) >= abs(T) - tol).sum())
    elif alternative == "greater":
        count = int((Ts >= T - tol).sum())
    else:
        count = int((Ts <= T + tol).sum())
    return (1.0 + count) / (n_flip + 1.0)


def bootstrap_indices(blocks: np.ndarray, strata: np.ndarray, gen: np.random.Generator
                      ) -> np.ndarray:
    """One cluster-bootstrap resample: within each stratum, draw as many blocks as it has, with
    replacement, and return the row indices of the drawn blocks (repeated as drawn)."""
    blocks, strata = np.asarray(blocks), np.asarray(strata)
    out = []
    for s in sorted(set(strata.tolist())):
        ids = sorted(set(blocks[strata == s].tolist()))
        drawn = gen.integers(0, len(ids), size=len(ids))
        for k in drawn:
            out.append(np.flatnonzero(blocks == ids[k]))
    return np.concatenate(out) if out else np.zeros(0, dtype=np.int64)


def ratio_bootstrap(num: np.ndarray, den: np.ndarray, strata: np.ndarray, n_boot: int,
                    gen: np.random.Generator) -> tuple[float, float]:
    """95 % percentile interval (core.numerics.percentile_interval) of sum(num) / sum(den) when
    blocks are resampled with replacement within strata. num and den hold one value per block,
    for example the hits and the pairs of a rate. The same interval as cluster_bootstrap with
    stat = ratio of sums, computed on block totals, vectorised over resamples."""
    num, den, strata = (np.asarray(num, dtype=np.float64), np.asarray(den, dtype=np.float64),
                        np.asarray(strata))
    if len(num) == 0:
        return math.nan, math.nan
    rn, rd = np.zeros(n_boot), np.zeros(n_boot)
    for s in sorted(set(strata.tolist())):
        idx = np.flatnonzero(strata == s)
        draws = idx[gen.integers(0, len(idx), size=(n_boot, len(idx)))]
        rn += num[draws].sum(axis=1)
        rd += den[draws].sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        reps = np.where(rd > 0, rn / np.where(rd > 0, rd, 1.0), np.nan)
    return percentile_interval(reps)


def cluster_bootstrap(values: np.ndarray, blocks: np.ndarray, strata: np.ndarray,
                      stat: Callable[[np.ndarray], float], n_boot: int,
                      gen: np.random.Generator) -> tuple[float, float]:
    """95 % percentile interval (core.numerics.percentile_interval) of stat(values[rows]) over
    n_boot cluster-bootstrap resamples, blocks resampled within strata. A stratum's block ids
    must not occur in another stratum."""
    values, blocks, strata = np.asarray(values), np.asarray(blocks), np.asarray(strata)
    for b in set(blocks.tolist()):
        if len(set(strata[blocks == b].tolist())) != 1:
            raise ValueError(f"block {b!r} lies in more than one stratum")
    # Precompute row lists once; the resample loop only draws.
    layout = []
    for s in sorted(set(strata.tolist())):
        ids = sorted(set(blocks[strata == s].tolist()))
        layout.append([np.flatnonzero(blocks == i) for i in ids])
    reps = np.empty(n_boot)
    for r in range(n_boot):
        parts = []
        for rows in layout:
            for k in gen.integers(0, len(rows), size=len(rows)):
                parts.append(rows[k])
        idx = np.concatenate(parts) if parts else np.zeros(0, dtype=np.int64)
        reps[r] = stat(values[idx])
    return percentile_interval(reps)
