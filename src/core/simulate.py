"""Layer 2: generate a synthetic ReplicatedCounts from a baseline, planted effects and beta.

The output keeps the template's units, features and strata, so it enters the transfer path
through the same door as real data.

`simulate` draws noise per unit and replicate (every unit draws its own profile in every
replicate) at a design's replicates and depths. `simulate_groups` (SC-47) draws noise per group
(every group draws one profile, shared by its units in every replicate, the model behind
`dispersion.between_groups`) and keeps the template's own replicates and per-replicate totals,
so a unit observed once stays observed once.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from . import numerics, rng
from .models import FittedModel
from .types import Design, Feature, Replicate, ReplicatedCounts


def baseline_eta(base: FittedModel | Mapping[str, np.ndarray],
                 template: ReplicatedCounts) -> dict[str, np.ndarray]:
    """eta0 per unit: log position_probs of a fitted baseline, or an explicit eta0 mapping."""
    if isinstance(base, Mapping):
        return {u.id: np.asarray(base[u.id], dtype=np.float64) for u in template.units}
    probs = base.position_probs(template, [u.id for u in template.units])
    return {u: np.log(q) for u, q in probs.items()}


def _effect(feature: Feature, k: int, coefficient: Any) -> np.ndarray:
    v = feature.values[k]
    if feature.kind == "BINARY":
        return float(np.asarray(coefficient).reshape(-1)[0]) * v.astype(np.float64)
    if feature.kind == "CATEGORICAL":
        coef = np.asarray(coefficient, dtype=np.float64)
        return np.where(v >= 0, coef[np.clip(v, 0, None)], 0.0)
    if feature.kind == "MULTI_CATEGORICAL":
        coef = np.asarray(coefficient, dtype=np.float64)
        return np.where(v >= 0, coef[np.clip(v, 0, None)], 0.0).sum(axis=1)
    x = v.reshape(len(v), -1).astype(np.float64)
    return x @ np.asarray(coefficient, dtype=np.float64).reshape(-1)


def planted_eta(eta0: Mapping[str, np.ndarray], template: ReplicatedCounts,
                plants: Sequence[tuple[str, Any]]) -> dict[str, np.ndarray]:
    """eta = eta0 + sum of coefficient x feature columns (a scalar for binary or continuous(1);
    one value per level or column otherwise)."""
    out = {}
    for k, u in enumerate(template.units):
        eta = np.array(eta0[u.id], dtype=np.float64)
        for name, coefficient in plants:
            eta = eta + _effect(template.feature(name), k, coefficient)
        out[u.id] = eta
    return out


def profile(eta: Mapping[str, np.ndarray]) -> dict[str, np.ndarray]:
    """p per unit (softmax of eta within the unit)."""
    ids = list(eta)
    if not ids:
        return {}
    lengths = [len(eta[u]) for u in ids]
    seg = np.repeat(np.arange(len(ids)), lengths)
    p = numerics.segment_softmax(np.concatenate([eta[u] for u in ids]), seg, len(ids))
    return dict(zip(ids, np.split(p, np.cumsum(lengths)[:-1]), strict=True))


def replicate_ids(design: Design) -> list[str]:
    return [f"R{r + 1}" for r in range(design.R)]


def draw_depths(template: ReplicatedCounts, design: Design,
                seed: int) -> dict[str, dict[str, int]]:
    """N[replicate][unit]: the fixed N, or Poisson(m x the unit's mean total over the template's
    independent replicates), shared across replicates. One generator derive(seed, "depth")
    draws the units in id order, so the depths do not depend on the template's unit order."""
    if design.N is not None:
        per_unit = {u.id: int(design.N) for u in template.units}
    else:
        reps = template.independent
        if not reps:
            raise ValueError("a depth multiplier needs a template with independent replicates")
        mean = np.mean([template.totals(r) for r in reps], axis=0)
        order = sorted(range(len(template.units)), key=lambda k: template.units[k].id)
        draws = rng.derive(seed, "depth").poisson(design.m * mean[order])
        per_unit = {template.units[k].id: int(n) for k, n in zip(order, draws, strict=True)}
    return {r: dict(per_unit) for r in replicate_ids(design)}


def draw_replicate(p: Mapping[str, np.ndarray], depths: Mapping[str, int], beta: float,
                   seed: int, replicate_id: str) -> dict[str, np.ndarray]:
    """Counts per unit: q ~ Dirichlet(beta p) (q = p if beta = inf), counts ~ Multinomial(N, q);
    generator derive(seed, "replicate", replicate_id, unit)."""
    out = {}
    for u, pu in p.items():
        gen = rng.derive(seed, "replicate", replicate_id, u)
        if math.isinf(beta):
            q = pu
        else:
            g = gen.standard_gamma(beta * pu)
            total = g.sum()
            # beta * p so small that every gamma draw underflows: the Dirichlet limit puts all
            # mass on one position, drawn with probability p.
            q = g / total if total > 0 else np.eye(len(pu))[gen.choice(len(pu), p=pu)]
        out[u] = gen.multinomial(int(depths[u]), q).astype(np.int64)
    return out


def template_depths(template: ReplicatedCounts) -> dict[str, dict[str, int]]:
    """N[replicate][unit]: the template's own totals, per independent replicate."""
    return {r: {u.id: int(n) for u, n in zip(template.units, template.totals(r), strict=True)}
            for r in template.independent}


def _dirichlet(gen: np.random.Generator, beta: float, p: np.ndarray) -> np.ndarray:
    """q ~ Dirichlet(beta p); q = p if beta = inf."""
    if math.isinf(beta):
        return p
    g = gen.standard_gamma(beta * p)
    total = g.sum()
    # beta * p so small that every gamma draw underflows: the Dirichlet limit puts all mass on
    # one position, drawn with probability p.
    q = g / total if total > 0 else np.eye(len(p))[gen.choice(len(p), p=p)]
    return np.asarray(q, dtype=np.float64)


def group_profiles(template: ReplicatedCounts, p: Mapping[str, np.ndarray],
                   depths: Mapping[str, Mapping[str, int]], beta: float,
                   seed: int) -> dict[str, np.ndarray]:
    """q per unit under the per-group model: the group draws w ~ Dirichlet(beta pbar), pbar
    the depth-weighted mean profile of its units (unweighted if they have no depth), and unit
    u takes q_u proportional to p_u w / pbar (q_u = w when the group's units share p);
    generator derive(seed, "group", group). The units of a group have equal lengths."""
    members: dict[str, list[str]] = {}
    for u in template.units:
        members.setdefault(u.group, []).append(u.id)
    out = {}
    for g in sorted(members):
        ids = sorted(members[g])
        if len({len(p[u]) for u in ids}) > 1:
            raise ValueError(f"group {g}: units of different lengths share no profile")
        weight = np.array([sum(d[u] for d in depths.values()) for u in ids], dtype=np.float64)
        if weight.sum() <= 0:
            weight = np.ones(len(ids))
        pbar = np.sum([w * p[u] for w, u in zip(weight, ids, strict=True)], axis=0) / weight.sum()
        tilt = _dirichlet(rng.derive(seed, "group", g), beta, pbar) / pbar
        for u in ids:
            q = p[u] * tilt
            out[u] = q / q.sum()
    return out


def draw_counts(q: Mapping[str, np.ndarray], depths: Mapping[str, int], seed: int,
                replicate_id: str) -> dict[str, np.ndarray]:
    """Counts per unit ~ Multinomial(N, q); generator derive(seed, "replicate", replicate_id,
    unit)."""
    return {u: rng.derive(seed, "replicate", replicate_id, u).multinomial(
        int(depths[u]), qu).astype(np.int64) for u, qu in q.items()}


def build_dataset(template: ReplicatedCounts, counts: Mapping[str, Mapping[str, np.ndarray]],
                  truth: Mapping) -> ReplicatedCounts:
    """Template units, covariates, hypotheses and strata; replicates R1..RR, all INDEPENDENT;
    provenance.synthetic = True, provenance.truth = truth."""
    reps = list(counts)
    return ReplicatedCounts(
        replicates=[Replicate(id=r, kind="INDEPENDENT", parent=None) for r in reps],
        units=template.units,
        channels=("main",),
        counts={(r, "main"): [counts[r][u.id] for u in template.units] for r in reps},
        covariates=template.covariates,
        strata=template.strata,
        hypotheses=template.hypotheses,
        mechanistic=template.mechanistic,
        provenance={"synthetic": True, "truth": truth,
                    "template": template.provenance.get("source")},
    )


def simulate(template: ReplicatedCounts, base: FittedModel | Mapping[str, np.ndarray],
             plants: Sequence[tuple[str, Any]], beta: float, design: Design,
             seed: int) -> ReplicatedCounts:
    p = profile(planted_eta(baseline_eta(base, template), template, plants))
    depths = draw_depths(template, design, seed)
    counts = {r: draw_replicate(p, depths[r], beta, seed, r) for r in replicate_ids(design)}
    truth = {"plants": [(name, np.asarray(c, dtype=np.float64)) for name, c in plants],
             "beta": float(beta), "design": design, "seed": int(seed)}
    return build_dataset(template, counts, truth)


def simulate_groups(template: ReplicatedCounts, base: FittedModel | Mapping[str, np.ndarray],
                    plants: Sequence[tuple[str, Any]], beta: float,
                    seed: int) -> ReplicatedCounts:
    """A synthetic dataset with the template's replicates and totals and one profile per group
    (`group_profiles`); the units of a group have equal lengths."""
    p = profile(planted_eta(baseline_eta(base, template), template, plants))
    depths = template_depths(template)
    q = group_profiles(template, p, depths, beta, seed)
    counts = {r: draw_counts(q, depths[r], seed, r) for r in depths}
    truth = {"plants": [(name, np.asarray(c, dtype=np.float64)) for name, c in plants],
             "beta": float(beta), "design": None, "seed": int(seed), "per_group": True}
    return build_dataset(template, counts, truth)
