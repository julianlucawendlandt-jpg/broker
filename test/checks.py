"""Statistical checks shared by the slow tests (chi-square goodness of fit, spec TH-03, S-05)."""
from __future__ import annotations

import numpy as np
from scipy import stats

MIN_P = 1e-5        # pass threshold of every goodness-of-fit test in the spec
MIN_EXPECTED = 5.0  # cells are merged until each expects at least this many draws


def gof_pvalue(draws: np.ndarray, pmf: np.ndarray) -> float:
    """Chi-square goodness of fit of integer draws in 0..len(pmf)-1 to `pmf`.

    Adjacent outcomes are merged left to right until each cell expects >= MIN_EXPECTED draws;
    a short remainder is merged into the last cell.
    """
    draws = np.asarray(draws, dtype=np.int64)
    assert draws.min() >= 0 and draws.max() < len(pmf), "draw outside the support"
    observed = np.bincount(draws, minlength=len(pmf)).astype(float)
    expected = len(draws) * np.asarray(pmf, dtype=float)
    cells_o, cells_e, acc_o, acc_e = [], [], 0.0, 0.0
    for o, e in zip(observed, expected, strict=True):
        acc_o, acc_e = acc_o + o, acc_e + e
        if acc_e >= MIN_EXPECTED:
            cells_o.append(acc_o)
            cells_e.append(acc_e)
            acc_o = acc_e = 0.0
    cells_o[-1] += acc_o
    cells_e[-1] += acc_e
    chi2 = float(np.sum((np.array(cells_o) - np.array(cells_e)) ** 2 / np.array(cells_e)))
    return float(stats.chi2.sf(chi2, len(cells_e) - 1))


def binomial_pmf(n: int, p: float) -> np.ndarray:
    return stats.binom.pmf(np.arange(n + 1), n, p)


def beta_binomial_pmf(n: int, a: float, b: float) -> np.ndarray:
    return stats.betabinom.pmf(np.arange(n + 1), n, a, b)
