"""Layer 2: did the success rate change between two versions, on the cases both ran?

Paired by case: each shared case contributes d = (its success share under the candidate) -
(its share under the reference), and the change is the mean of d over the cases of the scope
(OVERALL, or one slice). The interval resamples cases; p comes from random sign flips of d (the
exact randomisation test of "the version labels do not matter within a case").

Power plants a drop of delta into the candidate: both versions are simulated from each case's
own success probability (a draw from its posterior under a beta prior fitted to the pooled
runs, so hard cases stay hard in both), the candidate's lowered by delta.
"""
from __future__ import annotations

from typing import Any

import numpy as np

from core import rng

from . import slices, stats
from .types import OVERALL, EvalData, EvalSpec


def evidence(data: EvalData, reference: str, candidate: str, scope: str, spec: EvalSpec,
             alpha_eff: float, n_perm: int) -> dict[str, Any]:
    n_cases = len(data.cases)
    ra, rb = data.version == reference, data.version == candidate
    ka, na = stats.per_case(data.case[ra], data.success[ra], n_cases)
    kb, nb = stats.per_case(data.case[rb], data.success[rb], n_cases)
    both = (na > 0) & (nb > 0)
    inside = (np.ones(n_cases, dtype=bool) if scope == OVERALL
              else np.asarray(data.slices[scope], dtype=bool))
    idx = np.flatnonzero(both & inside)
    out: dict[str, Any] = {"n_cases": len(idx)}
    if len(idx) < spec.min_cases:
        return {**out, "status": "TOO_FEW_CASES"}
    rest = np.flatnonzero(both & ~inside)
    d_rest = kb[rest] / nb[rest] - ka[rest] / na[rest]
    ka, na, kb, nb = ka[idx], na[idx], kb[idx], nb[idx]
    ma, mb = ka / na, kb / nb
    d = mb - ma
    delta = float(d.mean())
    key = f"{reference}|{candidate}|{scope}"
    out.update(rate_reference=float(ma.mean()), rate_candidate=float(mb.mean()), delta=delta,
               ci=stats.bootstrap_mean(d, spec.n_boot, spec.seed, "compare|" + key))
    if scope != OVERALL and len(rest) >= spec.min_cases:
        # Is the change specific to the slice? Its change minus the change on the other cases.
        out.update(delta_rest=float(d_rest.mean()), excess=delta - float(d_rest.mean()),
                   ci_excess=stats.bootstrap_diff(d, d_rest, spec.n_boot, spec.seed,
                                                  "excess|" + key))
    signs = _signs(len(idx), n_perm, rng.derive(spec.seed, "flip", key))
    out["p"] = float(_flip_p(signs, d[:, None])[0])
    out["n_perm"] = n_perm

    rho = stats.icc(ka + kb, na + nb)
    out["icc"] = rho
    power = _power_curve(ka, na, kb, nb, rho, signs, alpha_eff, spec,
                         rng.derive(spec.seed, "sim", key))
    out["power"] = power(spec.delta_star)
    out["mde"] = slices.minimal_drop(power, float(((ka + kb) / (na + nb)).mean()),
                                     spec.power_target)
    out["alpha_power"] = alpha_eff
    return {**out, "status": "EVALUATED"}


def _signs(n: int, n_perm: int, gen: np.random.Generator) -> np.ndarray:
    return np.where(gen.random((n_perm, n)) < 0.5, -1.0, 1.0)


def _flip_p(signs: np.ndarray, d: np.ndarray) -> np.ndarray:
    """Two-sided sign-flip p value of mean(d) for each column of d (cases, S)."""
    observed = np.abs(d.mean(axis=0))
    null = np.abs(signs @ d) / d.shape[0]
    return (1.0 + (null >= observed[None, :] - 1e-12).sum(axis=0)) / (1.0 + signs.shape[0])


def _power_curve(ka: np.ndarray, na: np.ndarray, kb: np.ndarray, nb: np.ndarray,
                 rho: float | None, signs: np.ndarray, alpha_eff: float, spec: EvalSpec,
                 gen: np.random.Generator) -> Any:
    """delta -> power to detect a drop of delta from reference to candidate (a significant
    change in the right direction)."""
    k, n = ka + kb, na + nb
    pooled = float(k.sum() / n.sum())
    params = stats.beta_params(np.full(len(k), pooled), rho)
    s = spec.n_sim
    if params is None:
        latent = np.full((s, len(k)), pooled)
    else:
        latent = gen.beta(params[0] + k, params[1] + n - k, size=(s, len(k)))
    ua = gen.random((s, len(k), max(1, int(na.max()))))
    ub = gen.random((s, len(k), max(1, int(nb.max()))))
    cache: dict[float, float] = {}

    def power(delta: float) -> float:
        delta = round(float(delta), 6)
        if delta not in cache:
            sa = stats.binomial_crn(latent, na, ua) / na
            sb = stats.binomial_crn(np.clip(latent - delta, 0.0, 1.0), nb, ub) / nb
            d = (sb - sa).T                                     # (cases, S)
            p = _flip_p(signs, d)
            cache[delta] = float(np.mean((p <= alpha_eff) & (d.mean(axis=0) < 0)))
        return cache[delta]

    return power

