"""Oracle ground truth (SPEC 4.6).

Every configuration an endpoint needs is trained with the oracle seeds and scored on the audit
set. u_{c,s} is the mean audit loss of c under seed s; U(c) the mean over its seeds.
mu = U(Y) - U(X); SE(mu)^2 = SE_seed^2 + SE_audit^2 with SE_seed the sd over seeds of
u_{Y,s} - u_{X,s} over sqrt(n seeds), SE_audit the sd over audit examples of the seed-averaged
per-example difference over sqrt(audit size). Seeds whose fit failed are left out (the paired
SE_seed uses the seeds both configurations completed).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .types import Truth


@dataclass(frozen=True, eq=False)
class OracleStats:
    """u: per oracle seed (NaN where the fit failed); mean_loss: per audit example, the mean over
    the completed seeds (from the stored float32 seed-sum)."""
    u: np.ndarray
    mean_loss: np.ndarray

    @property
    def ok(self) -> np.ndarray:
        return np.isfinite(self.u)

    @property
    def n_ok(self) -> int:
        return int(self.ok.sum())

    @property
    def U(self) -> float:
        return float(self.u[self.ok].mean()) if self.n_ok else math.nan

    @property
    def se_seed(self) -> float:
        n = self.n_ok
        return float(self.u[self.ok].std(ddof=1) / math.sqrt(n)) if n >= 2 else math.nan

    @property
    def se_audit(self) -> float:
        m = self.mean_loss
        return float(m.std(ddof=1) / math.sqrt(len(m))) if len(m) >= 2 else math.nan


def region(mu: float, delta_star: float) -> str:
    """X if mu >= delta_star, Y if mu <= 0, ZONE in between; UNKNOWN if mu is not finite."""
    if not math.isfinite(mu):
        return "UNKNOWN"
    if mu >= delta_star:
        return "X"
    if mu <= 0:
        return "Y"
    return "ZONE"


def ambiguous(mu: float, se: float, delta_star: float, k: float = 2.0) -> bool:
    """mu lies within k SE of 0 or of delta_star."""
    if not (math.isfinite(mu) and math.isfinite(se)):
        return True
    return abs(mu) <= k * se or abs(mu - delta_star) <= k * se


def truth(ox: OracleStats, oy: OracleStats, delta_star: float, k: float = 2.0) -> Truth:
    mu = oy.U - ox.U
    both = ox.ok & oy.ok
    n = int(both.sum())
    diff = oy.u[both] - ox.u[both]
    se_seed = float(diff.std(ddof=1) / math.sqrt(n)) if n >= 2 else math.nan
    d = np.asarray(oy.mean_loss, np.float64) - np.asarray(ox.mean_loss, np.float64)
    se_audit = float(d.std(ddof=1) / math.sqrt(len(d))) if len(d) >= 2 else math.nan
    se = math.sqrt(se_seed ** 2 + se_audit ** 2)
    return Truth(mu=mu, se=se, region=region(mu, delta_star),
                 ambiguous=ambiguous(mu, se, delta_star, k), se_seed=se_seed, se_audit=se_audit)
