"""Layer 4: whether the parameters of a mechanistic model can be pinned down from the
observables at hand (Fisher spectrum), and which extra observable would help most."""
from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from . import numerics
from .models import Mechanistic
from .types import FrozenMap, IdentifiabilityResult

TOL = 1e-8     # scaled eigenvalues <= TOL x their max count as zero (jacobian noise ~1e-11)


@dataclass(frozen=True)
class Channel:
    """An observable: OCCUPANCY (fn gives logits over positions) or POISSON (fn gives the mean
    count, a scalar or one value per count), observed at `depth`."""
    name: str
    kind: str
    fn: Callable[[np.ndarray], Any]
    depth: float = 1.0


@dataclass(frozen=True, eq=False)
class Spectrum:
    eigenvalues: np.ndarray       # ascending
    null_directions: tuple        # unit vectors, first non-zero component positive


def jacobian(f: Callable[[np.ndarray], Any], theta: np.ndarray,
             analytic: Callable[[np.ndarray], np.ndarray] | None = None) -> np.ndarray:
    """d f / d theta: the analytic jacobian when provided, else central differences (1e-5)."""
    if analytic is not None:
        return np.asarray(analytic(theta), dtype=np.float64)
    return numerics.jacobian(f, theta)


def _occupancy(logits: np.ndarray, J: np.ndarray, N: float) -> np.ndarray:
    q = np.exp(logits - logits.max())
    q /= q.sum()
    return N * J.T @ (np.diag(q) - np.outer(q, q)) @ J


def fisher_occupancy(model: Mechanistic, theta: np.ndarray, N: float) -> np.ndarray:
    """N J' (diag q - q q') J, J the jacobian of the logits."""
    theta = np.asarray(theta, dtype=np.float64)
    return _occupancy(model.logits(theta), model.logit_jacobian(theta), N)


def fisher_poisson(channel: Channel, theta: np.ndarray) -> np.ndarray:
    """depth x sum_k lambda_k g_k g_k', g = d log lambda / d theta."""
    theta = np.asarray(theta, dtype=np.float64)
    lam = np.atleast_1d(np.asarray(channel.fn(theta), dtype=np.float64))
    g = jacobian(lambda th: np.log(np.atleast_1d(np.asarray(channel.fn(th), dtype=np.float64))),
                 theta)
    return channel.depth * (g.T * lam) @ g


def channel_information(channel: Channel, theta: np.ndarray) -> np.ndarray:
    if channel.kind == "POISSON":
        return fisher_poisson(channel, theta)
    if channel.kind == "OCCUPANCY":
        theta = np.asarray(theta, dtype=np.float64)
        logits = lambda th: np.atleast_1d(np.asarray(channel.fn(th), dtype=np.float64))  # noqa: E731
        return _occupancy(logits(theta), jacobian(logits, theta), channel.depth)
    raise ValueError(f"channel kind {channel.kind!r} not in (OCCUPANCY, POISSON)")


def total_information(model: Mechanistic, theta: np.ndarray, N: float,
                      channels: Sequence[Channel]) -> np.ndarray:
    """Occupancy information at depth N plus the information of every channel."""
    info = fisher_occupancy(model, theta, N)
    for c in channels:
        info = info + channel_information(c, theta)
    return info


def _scale(info: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(m, D^-1/2 I D^-1/2) with m = 1/sqrt(diag I), and m = 1 where the diagonal is 0 (such
    a parameter carries no information: its row of I is 0). Rank decisions are made on the
    scaled matrix so they do not depend on the units of the parameters."""
    d = np.diag(info)
    m = np.where(d > 0, 1.0 / np.sqrt(np.where(d > 0, d, 1.0)), 1.0)
    return m, m[:, None] * info * m[None, :]


def spectrum(info: np.ndarray, tol: float = TOL) -> Spectrum:
    """Eigenvalues of I, ascending. Null directions: the null space of the scaled information
    D^-1/2 I D^-1/2 (eigenvalues <= tol x its largest), mapped back to parameter coordinates,
    orthonormalised, first non-zero component positive."""
    info = np.asarray(info, dtype=np.float64)
    info = 0.5 * (info + info.T)
    values = np.linalg.eigvalsh(info)
    m, scaled = _scale(info)
    s_values, s_vectors = np.linalg.eigh(scaled)
    top = float(np.max(np.abs(s_values))) if len(s_values) else 0.0
    null = [m * s_vectors[:, j] for j in range(len(s_values))
            if top == 0.0 or s_values[j] <= tol * top]
    nulls = []
    if null:
        basis, _ = np.linalg.qr(np.stack(null, axis=1))
        for v in basis.T:
            first = v[np.flatnonzero(np.abs(v) > 1e-12)[0]]
            nulls.append(v if first > 0 else -v)
    return Spectrum(eigenvalues=values, null_directions=tuple(nulls))


def _ginv(info: np.ndarray, tol: float) -> np.ndarray:
    """A generalised inverse D^-1/2 (scaled)^+ D^-1/2. For c in the range of I (orthogonal to
    every null direction) c' G c equals c' I^+ c, without the scale dependence of a cutoff on
    I itself."""
    m, scaled = _scale(np.asarray(info, dtype=np.float64))
    return m[:, None] * np.linalg.pinv(scaled, rcond=tol, hermitian=True) * m[None, :]


def _touches_null(c: np.ndarray, nulls: Sequence[np.ndarray]) -> bool:
    scale = float(np.linalg.norm(c)) or 1.0
    return any(abs(float(c @ v)) > 1e-6 * scale for v in nulls)


def standard_errors(info: np.ndarray, tol: float = TOL) -> np.ndarray:
    """sqrt(diag I^-1); inf for every parameter with a component in a null direction."""
    sp = spectrum(info, tol)
    se = np.sqrt(np.clip(np.diag(_ginv(info, tol)), 0.0, None))
    for j in range(len(se)):
        if _touches_null(np.eye(len(se))[j], sp.null_directions):
            se[j] = math.inf
    return se


def contrast_se(info: np.ndarray, c: np.ndarray, tol: float = TOL) -> float:
    """sqrt(c' I+ c) if c is orthogonal to every null direction, else inf."""
    c = np.asarray(c, dtype=np.float64)
    if _touches_null(c, spectrum(info, tol).null_directions):
        return math.inf
    return float(math.sqrt(max(float(c @ _ginv(info, tol) @ c), 0.0)))


def contrast_status(se: float, se_max: float) -> str:
    """NON_IDENTIFIABLE if the contrast's SE is infinite (it touches a null direction);
    WEAKLY_IDENTIFIED if SE > se_max; else IDENTIFIED."""
    if math.isinf(se):
        return "NON_IDENTIFIABLE"
    return "WEAKLY_IDENTIFIED" if se > se_max else "IDENTIFIED"


def classify(sp: Spectrum, se: Sequence[float], se_max: float) -> str:
    """NON_IDENTIFIABLE if any null direction; WEAKLY_IDENTIFIED if any SE > se_max; else
    IDENTIFIED."""
    if sp.null_directions:
        return "NON_IDENTIFIABLE"
    if any(s > se_max for s in se):
        return "WEAKLY_IDENTIFIED"
    return "IDENTIFIED"


def rank_candidates(model: Mechanistic, theta: np.ndarray, N: float,
                    channels: Sequence[Channel], candidates: Sequence[Channel],
                    tol: float = TOL) -> list[Channel]:
    """Candidates by lambda_min of the information after adding each, descending; ties by name.
    lambda_min is taken as 0 whenever a null direction remains (eigenvalue <= tol x lambda_max),
    so numerical noise around zero cannot reorder tied candidates."""
    def lambda_min(c: Channel) -> float:
        sp = spectrum(total_information(model, theta, N, [*channels, c]), tol)
        return 0.0 if sp.null_directions else float(sp.eigenvalues[0])

    scored = [(lambda_min(c), c) for c in candidates]
    return [c for _, c in sorted(scored, key=lambda sc: (-sc[0], sc[1].name))]


def analyse(model: Mechanistic, theta: np.ndarray, N: float, channels: Sequence[Channel],
            candidates: Sequence[Channel], contrasts: Mapping[str, np.ndarray],
            se_max: float) -> IdentifiabilityResult:
    info = total_information(model, theta, N, channels)
    sp = spectrum(info)
    se = standard_errors(info)
    c_se = {name: contrast_se(info, c) for name, c in contrasts.items()}
    return IdentifiabilityResult(
        status=classify(sp, se, se_max),
        eigenvalues=tuple(float(v) for v in sp.eigenvalues),
        null_directions=tuple(sp.null_directions),
        se=tuple(float(s) for s in se),
        contrast_se=FrozenMap(c_se),
        contrast_status=FrozenMap({name: contrast_status(v, se_max) for name, v in c_se.items()}),
        ranking=tuple(c.name for c in rank_candidates(model, theta, N, channels, candidates)),
    )
