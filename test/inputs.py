"""The three test inputs of the spec: Tiny, Synthetic and TwoRate.

Written directly with NumPy and the `core.types` constructors, never with `core.simulate`, so a
simulator bug cannot hide in the test data. `tiny_fields()` returns the raw constructor
arguments so tests can inject invalid values before construction.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from core import types as t

LN2, LN3 = math.log(2.0), math.log(3.0)
MAIN = "main"

# --- Tiny -------------------------------------------------------------------------------------

UNIFORM = np.array([1 / 4, 1 / 4, 1 / 4, 1 / 4])
RAMP = np.array([1 / 8, 1 / 8, 1 / 4, 1 / 2])
TINY_COUNTS = {
    "R1": ([3, 1, 0, 4], [2, 2, 2, 2]),
    "R2": ([1, 1, 2, 4], [0, 4, 1, 1]),
    "R1a": ([2, 0, 0, 2], [1, 1, 1, 1]),
}


def tiny_fields(replicates: tuple[str, ...] = ("R1", "R2", "R1a")) -> dict[str, Any]:
    """Constructor arguments of Tiny (lists, so tests can mutate them)."""
    kinds = {"R1": ("INDEPENDENT", None), "R2": ("INDEPENDENT", None), "R1a": ("PSEUDO", "R1")}
    return {
        "replicates": [t.Replicate(id=r, kind=kinds[r][0], parent=kinds[r][1])
                       for r in replicates],
        "units": [t.Unit(id="u1", group="g1", length=4, anchor=0),
                  t.Unit(id="u2", group="g2", length=4, anchor=0)],
        "channels": [MAIN],
        "counts": {(r, MAIN): [list(c) for c in TINY_COUNTS[r]] for r in replicates},
        "covariates": {"pos": t.Feature(kind="CATEGORICAL", levels=4,
                                        values=[[0, 1, 2, 3], [0, 1, 2, 3]])},
        "strata": {"zone": [[0, 0, 1, 1], [0, 0, 1, 1]]},
        "hypotheses": {"h1": t.Feature(kind="BINARY", values=[[0, 0, 1, 1], [0, 0, 1, 1]])},
        "mechanistic": {},
        "provenance": {"source": "test:Tiny"},
    }


def tiny(replicates: tuple[str, ...] = ("R1", "R2", "R1a"),
         **overrides: Any) -> t.ReplicatedCounts:
    return t.ReplicatedCounts(**{**tiny_fields(replicates), **overrides})


def with_replicate(ds: t.ReplicatedCounts, rep_id: str, counts: list[Any]) -> t.ReplicatedCounts:
    """A copy of `ds` with an added (or replaced) independent replicate."""
    replicates = [r for r in ds.replicates if r.id != rep_id]
    replicates.append(t.Replicate(id=rep_id, kind="INDEPENDENT", parent=None))
    new_counts = {k: v for k, v in ds.counts.items() if k[0] != rep_id}
    new_counts[(rep_id, MAIN)] = [np.asarray(c, dtype=np.int64) for c in counts]
    return t.ReplicatedCounts(replicates=replicates, units=list(ds.units),
                              channels=list(ds.channels), counts=new_counts,
                              covariates=dict(ds.covariates), strata=dict(ds.strata),
                              hypotheses=dict(ds.hypotheses),
                              mechanistic=dict(ds.mechanistic), provenance=dict(ds.provenance))


def counts_of(ds: t.ReplicatedCounts, replicate: str) -> list[np.ndarray]:
    return [np.asarray(c) for c in ds.counts[(replicate, MAIN)]]


# --- Synthetic(delta, N, U, R, beta, seed) ----------------------------------------------------

L_SYN = 120
ZONE_WIDTH = 30
PER_ZONE = (4, 4, 4, 3)


@dataclass(frozen=True)
class Truth:
    p: np.ndarray        # (U, L) true profile
    delta: float
    beta: float


def eta0(length: int = L_SYN) -> np.ndarray:
    """Baseline profile eta0(i) = log(1 + 4 exp(-i / 12))."""
    return np.log1p(4.0 * np.exp(-np.arange(length) / 12.0))


def softmax(eta: np.ndarray) -> np.ndarray:
    z = np.exp(eta - eta.max(axis=-1, keepdims=True))
    return z / z.sum(axis=-1, keepdims=True)


def pause_labels(rng: np.random.Generator, n_units: int) -> np.ndarray:
    """Per unit, (4, 4, 4, 3) positions per zone drawn uniformly without replacement."""
    x = np.zeros((n_units, L_SYN), dtype=np.int64)
    for z, k in enumerate(PER_ZONE):
        keys = rng.random((n_units, ZONE_WIDTH))
        idx = np.argsort(keys, axis=1, kind="stable")[:, :k] + z * ZONE_WIDTH
        np.put_along_axis(x, idx, 1, axis=1)
    return x


def draw_counts(rng: np.random.Generator, p: np.ndarray, n: int, beta: float) -> np.ndarray:
    """Multinomial(n, q) per row, q = p (beta = inf) or q ~ Dirichlet(beta p)."""
    if math.isinf(beta):
        q = p
    else:
        g = rng.standard_gamma(beta * p)
        q = g / g.sum(axis=1, keepdims=True)
    return rng.multinomial(n, q).astype(np.int64)


def synthetic(delta: float = 0.5, N: int = 200, U: int = 500, R: int = 2,
              beta: float = math.inf, seed: int = 0) -> tuple[t.ReplicatedCounts, Truth]:
    """Draw order: labels, then counts of R1, R2, ... (each replicate independently)."""
    rng = np.random.default_rng(seed)
    x = pause_labels(rng, U)
    p = softmax(eta0()[None, :] + delta * x)
    reps = [f"R{r + 1}" for r in range(R)]
    counts = {(r, MAIN): list(draw_counts(rng, p, N, beta)) for r in reps}
    units = [t.Unit(id=f"u{u:04d}", group=f"g{u % 5}", length=L_SYN, anchor=0) for u in range(U)]
    positions = np.arange(L_SYN)
    ds = t.ReplicatedCounts(
        replicates=[t.Replicate(id=r, kind="INDEPENDENT", parent=None) for r in reps],
        units=units,
        channels=[MAIN],
        counts=counts,
        covariates={"pos": t.Feature(kind="CATEGORICAL", levels=L_SYN,
                                     values=[positions.copy() for _ in range(U)])},
        strata={"zone": [positions // ZONE_WIDTH for _ in range(U)]},
        hypotheses={"pause": t.Feature(kind="BINARY", values=[x[u] for u in range(U)])},
        mechanistic={},
        provenance={"source": "test:Synthetic", "seed": seed},
    )
    return ds, Truth(p=p, delta=delta, beta=beta)


# --- TwoRate ----------------------------------------------------------------------------------

def two_rate_logits(theta: np.ndarray) -> np.ndarray:
    """Occupancy logits of TwoRate: q(theta) = softmax(0, a - b)."""
    a, b = theta
    return np.array([0.0, a - b])


def two_rate_jacobian(theta: np.ndarray) -> np.ndarray:
    """Analytic jacobian of the logits (ID-07)."""
    return np.array([[0.0, 0.0], [1.0, -1.0]])


def two_rate() -> Any:
    # Imported here, not at the top: the layer-0 and layer-1 tests use this file before
    # core.models and core.identifiability exist.
    from core import models
    return models.Mechanistic(fn=two_rate_logits, theta0=np.zeros(2), prior_sd=1e6)


def channel(name: str) -> Any:
    """Candidate channels at theta0, each one Poisson count."""
    from core import identifiability
    means = {"C_a": lambda th: 10.0 * np.exp(th[0]),
             "C_ab": lambda th: 10.0 * np.exp(th[0] - th[1]),
             "C_0": lambda th: 10.0}
    return identifiability.Channel(name=name, kind="POISSON", fn=means[name], depth=1)


# --- AnalysisSpec -----------------------------------------------------------------------------

def spec(**overrides: Any) -> t.AnalysisSpec:
    """The acceptance-test default spec; tests override what they need."""
    fields: dict[str, Any] = {
        "hypotheses": ("pause",),
        "baseline_covariates": ("pos",),
        "strata": "zone",
        "delta_star": 0.5,
        "alpha": 0.05,
        "power_target": 0.8,
        "n_folds": None,
        "bin_widths": (1, 2, 4, 8),
        "depth_fractions": (1.0, 0.5, 0.25, 0.1),
        "agreement_threshold": 0.5,
        "min_total": 1,
        "prior_sd": 1.0,
        "se_max": 1.0,
        "n_perm": 99,
        "n_boot": 200,
        "n_sim": 100,
        "design_space": {"replicates": (2, 3, 4), "depth_multipliers": (1, 2, 4), "channels": ()},
        "prices": {"per_library": 1000.0, "per_million_reads": 10.0, "per_channel": {}},
        "metric": "loglik",
        "seed": 0,
    }
    fields.update(overrides)
    return t.AnalysisSpec(**fields)


def tiny_spec(**overrides: Any) -> t.AnalysisSpec:
    return spec(**{"hypotheses": ("h1",), **overrides})
