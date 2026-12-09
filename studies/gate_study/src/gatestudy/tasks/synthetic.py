"""Synthetic DGP of T1 and T2 (SPEC 4.1).

Base features z01..z16 are independent standard normals; eta = sum_j beta_j z_j + 0.5 z04 z05,
beta = 1 for z01-z06 (strong), kappa x (0.5, 1, 1.5, 2) for z07-z10 (weak), 0 for z11-z16 (null).
T1: y ~ Bernoulli(sigmoid(eta)). T2: y = eta + eps, eps ~ N(0, Var eta) with
Var eta = sum beta^2 + 0.25 (z04 z05 has unit variance and is uncorrelated with every z).
"""
from __future__ import annotations

import numpy as np

N_BASE = 16
STRONG = tuple(range(6))       # z01-z06
WEAK = tuple(range(6, 10))        # z07-z10
NULL = tuple(range(10, 16))       # z11-z16
WEAK_SCALE = (0.5, 1.0, 1.5, 2.0)
INTERACTION = (3, 4, 0.5)         # 0.5 z04 z05


def columns() -> tuple[str, ...]:
    return tuple(f"z{j + 1:02d}" for j in range(N_BASE))


def betas(kappa: float) -> np.ndarray:
    beta = np.zeros(N_BASE)
    beta[list(STRONG)] = 1.0
    beta[list(WEAK)] = kappa * np.asarray(WEAK_SCALE)
    return beta


def var_eta(kappa: float) -> float:
    return float(np.sum(betas(kappa) ** 2) + INTERACTION[2] ** 2)


def tags() -> dict[str, str]:
    out = {}
    for j, name in enumerate(columns()):
        out[name] = "STRONG" if j in STRONG else "WEAK" if j in WEAK else "NULL"
    return out


def generate(task: str, n: int, gen: np.random.Generator,
             kappa: float) -> tuple[np.ndarray, np.ndarray, tuple[str, ...]]:
    """(X, y, columns): n rows of z01..z16 and the target of `task` (T1 or T2)."""
    if task not in ("T1", "T2"):
        raise ValueError(f"task {task!r} is not synthetic")
    z = gen.standard_normal((n, N_BASE))
    a, b, w = INTERACTION
    eta = z @ betas(kappa) + w * z[:, a] * z[:, b]
    if task == "T1":
        y = (gen.random(n) < 1.0 / (1.0 + np.exp(-eta))).astype(np.int64)
    else:
        y = eta + gen.standard_normal(n) * np.sqrt(var_eta(kappa))
    return z, y, columns()
