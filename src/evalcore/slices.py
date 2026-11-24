"""Layer 2: does a slice explain one version's failures, beyond the baseline slices?

The evaluation core's counterpart of the recoverability core's T4-T9:

- held-out gain: a logistic model with the slice indicator against the baseline model, both
  fitted on the training cases of each case fold and scored on the held-out cases, in nats per
  case run (g). Its interval resamples cases.
- repeat consistency: the same fold models scored on each run (pass over the cases) alone.
- permutation null: the slice's labels shuffled across cases within each baseline cell; p is
  the share of shuffles with a gain at least as large.
- power: a drop of delta in the slice's success rate planted into the real data's template (the
  baseline model's rates, with the observed case-to-case variation), scored by the same test;
  the minimal detectable drop is the smallest delta reaching the power target.
- identifiability: whether the slice varies within the baseline cells at all, how much of it
  the baseline explains, and which other slices nearly coincide with it.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import numpy as np
from scipy.special import expit, log_expit

from core import rng

from . import stats
from .types import EvalData, EvalSpec

CHUNK = 1000            # permutations or simulations fitted per batch
MDE_STEPS = 10          # bisection steps of the minimal detectable drop
MAX_PERM = 50_000


class _Model:
    """The baseline and candidate cells and designs of one hypothesis over one version's
    cases."""

    def __init__(self, base_cols: Sequence[np.ndarray], n_cases: int):
        self.base_code, self.base_design = stats.cells(base_cols, n_cases)
        nb = self.base_design.shape[0]
        self.nb = nb
        self.cand_design = np.hstack([np.vstack([self.base_design, self.base_design]),
                                      np.repeat([[0.0], [1.0]], nb, axis=0)])

    def cand_code(self, h: np.ndarray) -> np.ndarray:
        return self.base_code + self.nb * np.asarray(h, dtype=np.int64)


def _fold_fits(model: _Model, h: np.ndarray, k: np.ndarray, n: np.ndarray, train: np.ndarray,
               prior_sd: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(baseline fit, candidate fit, candidate codes) on the training cases; h and k may be
    batched (P, N)."""
    code = model.cand_code(h)
    kb = stats.aggregate(model.base_code, k, model.nb, train)
    nb = stats.aggregate(model.base_code, n, model.nb, train)
    kc = stats.aggregate(code, k, 2 * model.nb, train)
    nc = stats.aggregate(code, n, 2 * model.nb, train)
    return (stats.fit(model.base_design, kb, nb, prior_sd),
            stats.fit(model.cand_design, kc, nc, prior_sd), code)


def heldout_gain(model: _Model, h: np.ndarray, k: np.ndarray, n: np.ndarray, fold: np.ndarray,
                 n_folds: int, prior_sd: float) -> np.ndarray:
    """g per batch entry: summed held-out log-likelihood gain of the candidate over the
    baseline, per case run. h and k are (N,) or (P, N); n is (N,)."""
    total = 0.0
    for f in range(n_folds):
        train = (fold >= 0) & (fold != f)
        test = fold == f
        if not test.any():
            continue
        bb, bc, code = _fold_fits(model, h, k, n, train, prior_sd)
        ll_b = stats.loglik(model.base_design, bb,
                            stats.aggregate(model.base_code, k, model.nb, test),
                            stats.aggregate(model.base_code, n, model.nb, test)).sum(1)
        ll_c = stats.loglik(model.cand_design, bc,
                            stats.aggregate(code, k, 2 * model.nb, test),
                            stats.aggregate(code, n, 2 * model.nb, test)).sum(1)
        total = total + (ll_c - ll_b)
    return np.asarray(total, dtype=np.float64) / n[fold >= 0].sum()


def case_log_ratios(model: _Model, h: np.ndarray, k: np.ndarray, n: np.ndarray,
                    fold: np.ndarray, n_folds: int,
                    prior_sd: float) -> tuple[np.ndarray, np.ndarray]:
    """Per case, from the fold in which it is held out: (dp, dq), the candidate's minus the
    baseline's log p and log (1 - p). A case's gain for any (successes s, runs r) is
    s * dp + (r - s) * dq."""
    dp, dq = np.zeros(len(n)), np.zeros(len(n))
    for f in range(n_folds):
        train = (fold >= 0) & (fold != f)
        test = fold == f
        if not test.any():
            continue
        bb, bc, code = _fold_fits(model, h, k, n, train, prior_sd)
        eta_b = (bb @ model.base_design.T)[0][model.base_code]
        eta_c = (bc @ model.cand_design.T)[0][code]
        dp[test] = (log_expit(eta_c) - log_expit(eta_b))[test]
        dq[test] = (log_expit(-eta_c) - log_expit(-eta_b))[test]
    return dp, dq


def permute_within(h: np.ndarray, cell: np.ndarray, eligible: np.ndarray, n_perm: int,
                   gen: np.random.Generator) -> np.ndarray:
    """(n_perm, N): h shuffled among the eligible cases of each cell."""
    out = np.broadcast_to(h, (n_perm, len(h))).copy()
    for c in np.unique(cell[eligible]):
        idx = np.flatnonzero(eligible & (cell == c))
        if len(idx) < 2:
            continue
        order = np.argsort(gen.random((n_perm, len(idx))), axis=1)
        out[:, idx] = h[idx][order]
    return out


def phi(a: np.ndarray, b: np.ndarray) -> float:
    """Pearson correlation of two binary indicators (NaN if either is constant)."""
    a, b = a.astype(np.float64), b.astype(np.float64)
    sa, sb = a.std(), b.std()
    if sa == 0 or sb == 0:
        return math.nan
    return float(((a - a.mean()) * (b - b.mean())).mean() / (sa * sb))


def identifiability(h: np.ndarray, cell: np.ndarray, eligible: np.ndarray) -> tuple[bool, float]:
    """(structural, r2): structural when h is constant within every baseline cell (the slice is
    a function of the baseline slices); r2 is the share of h's variance the cells explain."""
    x = h[eligible].astype(np.float64)
    c = cell[eligible]
    total = x.var() * len(x)
    within = 0.0
    varies = False
    for v in np.unique(c):
        part = x[c == v]
        within += part.var() * len(part)
        varies |= part.min() != part.max()
    r2 = 1.0 - within / total if total > 0 else 1.0
    return (not varies), float(r2)


def evidence(data: EvalData, version: str, h_name: str, spec: EvalSpec, alpha_eff: float,
             n_perm: int) -> dict[str, Any]:
    """Every number the verdict of (version, h_name) needs. "status" is EVALUATED, or the
    reason it is not (TOO_FEW_CASES, NON_IDENTIFIABLE)."""
    rows = data.version == version
    n_cases = len(data.cases)
    k, n = stats.per_case(data.case[rows], data.success[rows], n_cases)
    eligible = n > 0
    h = np.asarray(data.slices[h_name], dtype=bool)
    n_in, n_out = int((eligible & h).sum()), int((eligible & ~h).sum())
    out: dict[str, Any] = {"n_in": n_in, "n_out": n_out}
    means = stats.case_means(k, n)
    out["rate_in"] = float(means[eligible & h].mean()) if n_in else math.nan
    out["rate_out"] = float(means[eligible & ~h].mean()) if n_out else math.nan
    if min(n_in, n_out) < spec.min_cases:
        return {**out, "status": "TOO_FEW_CASES"}

    model = _Model([np.asarray(data.slices[b], dtype=bool) for b in spec.baseline], n_cases)
    structural, r2 = identifiability(h, model.base_code, eligible)
    out["r2_baseline"] = r2
    others = [s for s in data.slices if s != h_name and s not in spec.baseline]
    overlaps = {}
    for s in others:
        r = phi(h[eligible], np.asarray(data.slices[s], dtype=bool)[eligible])
        if not math.isnan(r) and abs(r) >= spec.overlap_threshold and r > -1 + 1e-9:
            overlaps[s] = round(r, 4)
    out["overlaps"] = dict(sorted(overlaps.items()))
    if structural:
        return {**out, "status": "NON_IDENTIFIABLE"}
    out["weak"] = r2 >= 0.9

    seed = spec.seed
    fold = stats.folds(n_cases, eligible, spec.n_folds, seed, version)
    dp, dq = case_log_ratios(model, h, k, n, fold, spec.n_folds, spec.prior_sd)
    gains = k * dp + (n - k) * dq
    g = float(gains[eligible].sum() / n[eligible].sum())
    out["g"] = g
    out["ci"] = stats.bootstrap_ratio(gains[eligible], n[eligible], spec.n_boot, seed,
                                      f"gain|{version}|{h_name}")

    per_run = {}
    for run in sorted(set(data.run[rows].tolist())):
        sel = rows & (data.run == run)
        kr, nr = stats.per_case(data.case[sel], data.success[sel], n_cases)
        if nr[eligible].sum() > 0:
            per_run[run] = float((kr * dp + (nr - kr) * dq)[eligible].sum()
                                 / nr[eligible].sum())
    out["per_run"] = per_run
    out["consistent"] = ("NA" if len(per_run) < 2 else
                         "TRUE" if all(v > 0 for v in per_run.values()) else "FALSE")

    gen = rng.derive(seed, "perm", version, h_name)
    null = []
    for start in range(0, n_perm, CHUNK):
        size = min(CHUNK, n_perm - start)
        hp = permute_within(h, model.base_code, eligible, size, gen)
        null.append(heldout_gain(model, hp, k, n, fold, spec.n_folds, spec.prior_sd))
    null_arr = np.concatenate(null)
    out["p"] = float(stats.perm_p(null_arr, np.array([g]))[0])
    out["n_perm"] = n_perm

    rho = stats.icc(k, n)
    out["icc"] = rho
    power_fn = _power_curve(model, h, k, n, eligible, fold, rho, null_arr, alpha_eff, spec,
                            rng.derive(seed, "sim", version, h_name))
    out["power"] = power_fn(spec.delta_star)
    out["mde"] = minimal_drop(power_fn, float(out["rate_in"]), spec.power_target)
    out["alpha_power"] = alpha_eff
    return {**out, "status": "EVALUATED"}


def _power_curve(model: _Model, h: np.ndarray, k: np.ndarray, n: np.ndarray,
                 eligible: np.ndarray, fold: np.ndarray, rho: float | None, null: np.ndarray,
                 alpha_eff: float, spec: EvalSpec, gen: np.random.Generator) -> Any:
    """delta -> power to detect a drop of delta in the slice's success rate, under the template
    of the baseline model (no slice effect) with the observed case-to-case variation. Common
    random numbers across deltas keep the curve monotone enough for bisection."""
    bb = stats.fit(model.base_design,
                   stats.aggregate(model.base_code, k, model.nb, eligible),
                   stats.aggregate(model.base_code, n, model.nb, eligible), spec.prior_sd)
    mean = expit((bb @ model.base_design.T)[0][model.base_code])
    params = stats.beta_params(mean, rho)
    s = spec.n_sim
    latent = (np.broadcast_to(mean, (s, len(mean))) if params is None
              else gen.beta(params[0], params[1], size=(s, len(mean))))
    uniforms = gen.random((s, len(n), max(1, int(n.max()))))
    cache: dict[float, float] = {}

    def power(delta: float) -> float:
        delta = round(float(delta), 6)
        if delta not in cache:
            p = np.clip(latent - delta * h[None, :], 0.0, 1.0)
            ks = stats.binomial_crn(p, n, uniforms)
            gains = np.concatenate([
                heldout_gain(model, h, ks[i:i + CHUNK], n, fold, spec.n_folds, spec.prior_sd)
                for i in range(0, s, CHUNK)])
            cache[delta] = float(np.mean(stats.perm_p(null, gains) <= alpha_eff))
        return cache[delta]

    return power


def minimal_drop(power: Any, ceiling: float, target: float) -> float | None:
    """The smallest drop in (0, ceiling] with power >= target, by bisection; None when even
    the largest possible drop (the slice's whole success rate) falls short."""
    if not ceiling > 0 or power(ceiling) < target:
        return None
    lo, hi = 0.0, ceiling
    for _ in range(MDE_STEPS):
        mid = (lo + hi) / 2
        if power(mid) >= target:
            hi = mid
        else:
            lo = mid
    return float(hi)


def n_perm_for(spec: EvalSpec, m: int) -> int:
    """Enough permutations that p can reach the level the power uses (alpha / m)."""
    need = math.ceil(2 * max(m, 1) / spec.alpha)
    return int(min(MAX_PERM, max(spec.n_perm, need)))
