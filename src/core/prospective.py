"""Layer 6: experiment planning, the second entry point next to `planner`.

`planner` analyses data that exists; `prospective` answers "which experiment do I need to
detect this effect" from a template of the data an experiment will produce. It never imports
`planner`.

Why one signal is enough: the forecast needs the signal per read s, F, the reads N and the
constants d and K, and only s needs the information matrix. The information matrix is linear in
the depths, so scaling every depth by m leaves s unchanged (PR-03); the plant is linear in delta,
so s(delta) = delta^2 s(1). `plan` therefore computes s_unit once, at delta = 1 and the reference
depths, and every other answer is arithmetic on it through `forecast.gain_distribution` and
`forecast.power_from`.

Arguments named `t` are the reference depths: reads per unit and library at m = 1, in the
template's unit order.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import numpy as np

from . import __version__, binning, design, forecast, models, power, rng
from . import scenario as sc
from .types import (Design, FrozenMap, PlanResult, PlanSpec, PowerResult, ReplicatedCounts,
                    Scenario, flagged_count)

MDE_MAX = 10.0              # the largest effect the MDE search considers
MAX_UNIT_FACTOR = 1000.0    # the largest factor on the number of variants


def signal_per_read(template: ReplicatedCounts, base: Any, components: Sequence[str],
                    plant: Mapping[str, Any], depths: Mapping[str, float]) -> float:
    """s = b' I_h b / (2 sum N) of the plant b: forecast.information_matrix and
    forecast.signal_from_plant, nothing else."""
    i_h, n_total = forecast.information_matrix(template, base, tuple(components), depths)
    b = forecast.stacked_plant(template, tuple(components), plant)
    return forecast.signal_from_plant(b, i_h, n_total)


def f_of(n: np.ndarray, beta: float) -> float:
    """F = sum n phi(n, beta) / sum n, the expression forecast.forecast computes; 1 at
    beta = inf (an explicit branch, PR-16)."""
    if math.isinf(beta):
        return 1.0
    return float(np.sum(n * (n + beta) / (1.0 + beta)) / np.sum(n))


def _power(s: float, F: float, N: float, d: int, K: int, alpha: float) -> float:
    return forecast.power_from(forecast.gain_distribution(s, F, d, N, K), alpha)[1]


def power_of(s: float, t: np.ndarray, beta: float, d: int, K: int, alpha: float,
             m: float = 1.0, units: float = 1.0) -> float:
    """The forecast power at signal s with every depth multiplied by m and the number of
    variants by `units` (the per-unit depth distribution fixed: N scales, F does not)."""
    n = m * np.asarray(t, dtype=np.float64)
    return _power(s, f_of(n, beta), units * float(n.sum()), d, K, alpha)


def saturated_power(s: float, t: np.ndarray, beta: float, d: int, K: int,
                    alpha: float) -> float:
    """The power as every depth grows without bound. F / N tends to
    c = sum t^2 / ((1 + beta) (sum t)^2), and gain_distribution becomes a function of c alone:
    mu = s - c d K / (2 (K - 1)), sd^2 = 2 c s + K c^2 d rho (1 + rho / 2), mu0 and sd0 the
    same at s = 0, rho = 1 / (K - 1). At beta = inf, c = 0: 1 if s > 0, else 0."""
    if math.isinf(beta):
        return 1.0 if s > 0 else 0.0
    n = np.asarray(t, dtype=np.float64)
    c = float(np.sum(n * n)) / ((1.0 + beta) * float(n.sum()) ** 2)
    rho = 1.0 / (K - 1)
    shift = c * d * K / (2.0 * (K - 1))
    noise = K * c * c * d * rho * (1.0 + rho / 2.0)
    return forecast.power_from((s - shift, math.sqrt(2.0 * c * s + noise), -shift,
                                math.sqrt(noise)), alpha)[1]


def _bisect(reaches: Callable[[float], bool], lo: float, hi: float, tolerance: float,
            steps: int = 200) -> float:
    """The upper end of a bracket (lo, hi], reaches(lo) False and reaches(hi) True, halved
    until hi - lo <= tolerance x hi or `steps` halvings."""
    for _ in range(steps):
        if hi - lo <= tolerance * hi:
            break
        mid = 0.5 * (lo + hi)
        lo, hi = (lo, mid) if reaches(mid) else (mid, hi)
    return hi


def minimum_detectable_effect(s_unit: float, t: np.ndarray, beta: float, d: int, K: int,
                              alpha: float, target: float, m: float = 1.0) -> float | None:
    """The smallest delta in (0, MDE_MAX] whose power at depth multiplier m reaches the target;
    None if s_unit <= 0 or MDE_MAX does not reach it. Power rises with the signal when
    alpha < 0.5 (PR-07), and at delta = 0 it is alpha, below the target, so bisection finds
    it."""
    if s_unit <= 0:
        return None
    n = m * np.asarray(t, dtype=np.float64)
    F, N = f_of(n, beta), float(n.sum())

    def reaches(delta: float) -> bool:
        return _power(delta * delta * s_unit, F, N, d, K, alpha) >= target

    return _bisect(reaches, 0.0, MDE_MAX, 1e-10) if reaches(MDE_MAX) else None


def required_units(s: float, t: np.ndarray, beta: float, d: int, K: int, alpha: float,
                   target: float) -> float | None:
    """The factor u on the number of variants above which the power stays at the target, on
    the grid u_min 2^j up to MAX_UNIT_FACTOR, u_min = 2 K / n_units (two units per fold).
    Power in u is not monotone for every target, so this is the last crossing: None if no grid
    point reaches the target, u_min if the smallest does, else the bisection (relative 1e-9)
    between the last grid point below the target and the next."""
    n = np.asarray(t, dtype=np.float64)
    F, N = f_of(n, beta), float(n.sum())

    def reaches(u: float) -> bool:
        return _power(s, F, u * N, d, K, alpha) >= target

    grid = []
    u = 2.0 * K / len(n)
    while u <= MAX_UNIT_FACTOR:
        grid.append(u)
        u *= 2.0
    hits = [reaches(u) for u in grid]
    if not any(hits) or not hits[-1]:
        return None
    if all(hits):
        return grid[0]
    j = max(k for k, hit in enumerate(hits) if not hit)
    return _bisect(reaches, grid[j], grid[j + 1], 1e-9)


def _confirm(template: ReplicatedCounts, base: Any, components: tuple[str, ...],
             unit_plant: Mapping[str, Any], beta: float, spec: PlanSpec,
             reference: Design) -> PowerResult:
    """core.power.estimate at the reference design, the plant at spec.effect (PR-15)."""
    covariates = base.model.covariates
    return power.estimate(
        template=template, base=base, h=components[0], delta=spec.effect, beta=beta,
        design=reference, baseline=models.GLM(covariates, [], 1.0),
        candidate=models.GLM(covariates, list(components), 1.0), n_folds=None,
        bin_map=binning.bin_map(template.units, 1), min_total=1, n_sim=spec.n_sim,
        alpha=spec.alpha, seed=rng.derive_seed(spec.seed, "plan", "confirm"),
        plants=[(c, spec.effect * np.asarray(unit_plant[c], dtype=np.float64))
                for c in components])


def plan(template: ReplicatedCounts, base: Any, components: Sequence[str],
         unit_plant: Mapping[str, Any], beta: float, spec: PlanSpec, reference: Design,
         base_reads: float, provenance: Mapping, assumptions: Mapping) -> PlanResult:
    """The PlanResult of any template (a scenario's, or later a pilot dataset's).

    `unit_plant` is the plant at delta = 1 ({component: coefficients}); `reference` a
    depth-multiplier design (m = 1.0 for a scenario); `base_reads` the reads per library at
    m = 1 (for the cost); `provenance` and `assumptions` are reported as given."""
    components = tuple(components)
    ids = [u.id for u in template.units]
    depth_map = forecast.design_depths(template, Design(R=reference.R, m=1.0))
    t = np.array([depth_map[u] for u in ids])
    s_unit = signal_per_read(template, base, components, unit_plant, depth_map)  # only call
    d = sum(template.feature(c).n_columns for c in components)
    K = len({u.group for u in template.units})
    s = spec.effect ** 2 * s_unit
    m = reference.m

    def evaluate(candidate: Design) -> float:
        # The forecast ignores R (D-7, PR-05); design.choose builds multiplier designs only.
        assert candidate.N is None
        return power_of(s, t, beta, d, K, spec.alpha, m=candidate.m)

    saturated = saturated_power(s, t, beta, d, K, spec.alpha)
    factor = required_units(s, m * t, beta, d, K, spec.alpha, spec.power_target)
    return PlanResult(
        provenance=FrozenMap(provenance),
        reference=reference,
        power=power_of(s, t, beta, d, K, spec.alpha, m=m),
        s_unit=s_unit, d=d, K=K, F=f_of(m * t, beta), N=float((m * t).sum()),
        n_eff_max=1.0 + beta,
        mde=minimum_detectable_effect(s_unit, t, beta, d, K, spec.alpha, spec.power_target,
                                      m=m),
        saturated_power=saturated,
        depth_can_reach_target=saturated >= spec.power_target,
        required_units=None if factor is None else math.ceil(factor * len(t)),
        designs=design.choose(spec.design_space, spec.prices, base_reads, evaluate,
                              spec.power_target),
        confirmation=(_confirm(template, base, components, unit_plant, beta, spec, reference)
                      if spec.n_sim > 0 else None),
        assumptions=FrozenMap(assumptions))


def _fold(x: float) -> float:
    """e^x; inf where it overflows (a log-ratio effect beyond about 709)."""
    return math.exp(x) if x < math.log(np.finfo(np.float64).max) else math.inf


def _assumptions(s: Scenario, spec: PlanSpec) -> dict[str, Any]:
    """Every number a scenario's plan rests on, in the order of PR-14."""
    depths = sc.unit_depths(s)
    p90, p10 = (float(x) for x in np.percentile(depths, [90, 10]))
    return {"beta": s.beta, "n_eff_max": 1.0 + s.beta, "depth_spread": s.depth_spread,
            "depth_p90_p10": math.inf if p10 == 0 else p90 / p10,
            "baseline": tuple(float(x) for x in sc.bin_shares(s)),
            "prevalence": s.prevalence, "n_flagged": flagged_count(s.n_units, s.prevalence),
            "effect": spec.effect, "effect_fold": _fold(spec.effect), "n_folds": s.n_folds,
            "reads_per_unit_mean": float(depths.mean()), "replicates_affect_power": False}


def run(scenario: Scenario, spec: PlanSpec) -> PlanResult:
    """The plan of a scenario: its template (core.scenario.build), the baseline at its bin
    shares, the trend plant (D-3) and the reference design Design(R=n_replicates, m=1.0)."""
    template = sc.build(scenario)
    try:
        provenance = {"template": template.content_hash, "scenario": scenario.content_hash,
                      "spec": spec.content_hash, "core_version": __version__}
        return plan(template, sc.baseline_fit(template, sc.bin_shares(scenario)),
                    (sc.HYPOTHESIS,), {sc.HYPOTHESIS: sc.trend(scenario.n_bins, 1.0)},
                    scenario.beta, spec, Design(R=scenario.n_replicates, m=1.0),
                    scenario.reads_per_library, provenance, _assumptions(scenario, spec))
    finally:
        # The template is this call's own: drop the design matrices cached for its features,
        # so a long-running process (the service) does not keep every plan's matrices.
        models.release_designs([*template.covariates.values(), *template.hypotheses.values()])
