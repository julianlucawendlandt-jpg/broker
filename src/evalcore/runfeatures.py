"""Layer 2: does a run feature explain one version's failures, beyond the baseline slices?

A run feature is something that happened in one case run (a step pattern of a workflow run); it
can differ between the runs of one case, unlike a slice. The test is `slices`'s, with the case
run as the unit:

- held-out gain: the baseline model against the baseline plus the feature, fitted on the runs
  of the training cases of each case fold and scored on the runs of the held-out cases, in nats
  per case run. Folds, the gain interval and the repeat consistency all keep a case's runs
  together.
- null, WITHIN_CASE (whenever at least `min_cases` cases have runs with and without the
  feature): the feature shuffled among the runs of each case. Every case keeps how often the
  feature occurred in it, so a feature that merely marks hard cases (the agent calls a tool on
  difficult documents) keeps its gain in the null and is not confirmed; only a feature whose
  runs fail more than the other runs *of the same case* is.
- null, BETWEEN_CASES (when the feature never varies within a case, e.g. one run per case): the
  cases' feature values shuffled across cases within each baseline cell, as for a slice. Case
  difficulty is then not separated from the feature, which the verdict marks
  BETWEEN_CASES_ONLY.
- power: a drop of delta planted into the runs with the feature, on the template of the
  baseline model with the observed case-to-case variation (`slices`'s template), scored by the
  same test against the same null.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np
from scipy.special import expit

from core import rng

from . import slices, stats
from .slices import CHUNK
from .types import EvalData, EvalSpec

NULLS = ("WITHIN_CASE", "BETWEEN_CASES")


def permute_in_groups(x: np.ndarray, group: np.ndarray, n_perm: int,
                      gen: np.random.Generator) -> np.ndarray:
    """(n_perm, N): x shuffled among the entries of each group (integer group ids)."""
    order = np.argsort(group, kind="stable")
    key = group[order][None, :].astype(np.float64) + gen.random((n_perm, len(x)))
    perm = np.argsort(key, axis=1)      # blocks stay in place: the integer part dominates
    out = np.empty((n_perm, len(x)), dtype=x.dtype)
    out[:, order] = x[order][perm]
    return out


def _case_counts(case: np.ndarray, x: np.ndarray, n_cases: int) -> tuple[np.ndarray, np.ndarray]:
    """(runs with the feature, runs without) per case."""
    with_x = np.bincount(case, weights=x.astype(np.float64), minlength=n_cases)
    without = np.bincount(case, weights=(~x).astype(np.float64), minlength=n_cases)
    return with_x, without


def evidence(data: EvalData, version: str, name: str, spec: EvalSpec, alpha_eff: float,
             n_perm: int) -> dict[str, Any]:
    """Every number the verdict of (version, run feature `name`) needs, in the keys of
    `slices.evidence` plus `null`, `cases_in`, `cases_out` and `informative_cases`. n_in and
    n_out count case runs. "status" is EVALUATED, or why not (TOO_FEW_CASES,
    TOO_FEW_INFORMATIVE_CASES, NON_IDENTIFIABLE)."""
    rows = np.flatnonzero(data.version == version)
    n_cases = len(data.cases)
    case = data.case[rows]
    y = data.success[rows]
    x = np.asarray(data.features[name], dtype=bool)[rows]
    with_x, without = _case_counts(case, x, n_cases)
    informative = (with_x > 0) & (without > 0)
    out: dict[str, Any] = {
        "n_in": int(x.sum()), "n_out": int((~x).sum()),
        "cases_in": int((with_x > 0).sum()), "cases_out": int((without > 0).sum()),
        "informative_cases": int(informative.sum()),
        "rate_in": float(y[x].mean()) if x.any() else math.nan,
        "rate_out": float(y[~x].mean()) if (~x).any() else math.nan}
    if min(out["cases_in"], out["cases_out"]) < spec.min_cases:
        return {**out, "status": "TOO_FEW_CASES"}
    if out["informative_cases"] >= spec.min_cases:
        null_kind = "WITHIN_CASE"
    elif out["informative_cases"] == 0:
        null_kind = "BETWEEN_CASES"
    else:
        return {**out, "status": "TOO_FEW_INFORMATIVE_CASES"}
    out["null"] = null_kind

    base_case = [np.asarray(data.slices[b], dtype=bool) for b in spec.baseline]
    model = slices._Model([col[case] for col in base_case], len(rows))
    cell_case, _ = stats.cells(base_case, n_cases)
    structural, r2 = slices.identifiability(x, model.base_code, np.ones(len(rows), dtype=bool))
    out["r2_baseline"] = r2
    overlaps = {}
    others = [(f, np.asarray(v, dtype=bool)[rows]) for f, v in data.features.items() if f != name]
    others += [(s, np.asarray(v, dtype=bool)[case]) for s, v in data.slices.items()
               if s not in spec.baseline]
    for other, values in others:
        r = slices.phi(x, values)
        if not math.isnan(r) and abs(r) >= spec.overlap_threshold and r > -1 + 1e-9:
            overlaps[other] = round(r, 4)
    out["overlaps"] = dict(sorted(overlaps.items()))
    if structural:
        return {**out, "status": "NON_IDENTIFIABLE"}
    out["weak"] = r2 >= 0.9

    seed = spec.seed
    k = y.astype(np.float64)
    n = np.ones(len(rows))
    k_case, n_case = stats.per_case(case, y, n_cases)
    eligible = n_case > 0
    fold = stats.folds(n_cases, eligible, spec.n_folds, seed, version)[case]
    dp, dq = slices.case_log_ratios(model, x, k, n, fold, spec.n_folds, spec.prior_sd)
    gains = k * dp + (n - k) * dq
    out["g"] = float(gains.sum() / n.sum())
    g_case = np.bincount(case, weights=gains, minlength=n_cases)
    out["ci"] = stats.bootstrap_ratio(g_case[eligible], n_case[eligible], spec.n_boot, seed,
                                      f"gain|{version}|{name}")

    passes = data.run[rows]
    per_run = {p: float(gains[passes == p].mean()) for p in sorted(set(passes.tolist()))}
    out["per_run"] = per_run
    out["consistent"] = ("NA" if len(per_run) < 2 else
                         "TRUE" if all(v > 0 for v in per_run.values()) else "FALSE")

    gen = rng.derive(seed, "perm-run", version, name)
    x_case = with_x > 0                  # BETWEEN_CASES: x is constant within every case

    def shuffled(size: int) -> np.ndarray:
        if null_kind == "WITHIN_CASE":
            return permute_in_groups(x, case, size, gen)
        return slices.permute_within(x_case, cell_case, eligible, size, gen)[:, case]

    null = [slices.heldout_gain(model, shuffled(min(CHUNK, n_perm - start)), k, n, fold,
                                spec.n_folds, spec.prior_sd)
            for start in range(0, n_perm, CHUNK)]
    null_arr = np.concatenate(null)
    out["p"] = float(stats.perm_p(null_arr, np.array([out["g"]]))[0])
    out["n_perm"] = n_perm

    rho = stats.icc(k_case, n_case)
    out["icc"] = rho
    power_fn = _power_curve(model, x, k, n, case, cell_case, fold, rho, null_arr, alpha_eff,
                            spec, rng.derive(seed, "sim-run", version, name))
    out["power"] = power_fn(spec.delta_star)
    out["mde"] = slices.minimal_drop(power_fn, float(out["rate_in"]), spec.power_target)
    out["alpha_power"] = alpha_eff
    return {**out, "status": "EVALUATED"}


def _power_curve(model: Any, x: np.ndarray, k: np.ndarray, n: np.ndarray, case: np.ndarray,
                 cell_case: np.ndarray, fold: np.ndarray, rho: float | None, null: np.ndarray,
                 alpha_eff: float, spec: EvalSpec, gen: np.random.Generator) -> Any:
    """delta -> power to detect a drop of delta in the success of the runs with the feature.
    Each case draws its success probability from the baseline template (beta with intraclass
    correlation rho); its runs succeed independently, minus delta where the feature is present.
    Common random numbers across deltas, as in `slices`."""
    bb = stats.fit(model.base_design, stats.aggregate(model.base_code, k, model.nb),
                   stats.aggregate(model.base_code, n, model.nb), spec.prior_sd)
    mean_case = expit((bb @ model.base_design.T)[0][cell_case])
    params = stats.beta_params(mean_case, rho)
    s = spec.n_sim
    latent = (np.broadcast_to(mean_case, (s, len(mean_case))) if params is None
              else gen.beta(params[0], params[1], size=(s, len(mean_case))))
    uniforms = gen.random((s, len(x)))
    base_p = latent[:, case]
    cache: dict[float, float] = {}

    def power(delta: float) -> float:
        delta = round(float(delta), 6)
        if delta not in cache:
            ks = (uniforms < np.clip(base_p - delta * x[None, :], 0.0, 1.0)).astype(np.float64)
            gains = np.concatenate([
                slices.heldout_gain(model, x, ks[i:i + CHUNK], n, fold, spec.n_folds,
                                    spec.prior_sd)
                for i in range(0, s, CHUNK)])
            cache[delta] = float(np.mean(stats.perm_p(null, gains) <= alpha_eff))
        return cache[delta]

    return power
