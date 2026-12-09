"""Redundancy detection on a linear working design with the framework's Fisher spectrum
(SPEC 7.6).

1. The training rows and every component's columns. One-hot groups are reference-coded by
   omitting one level, and zero-variance columns are dropped. Zero-variance columns are dropped
   first and the reference is then the first remaining level: the spec lists the two steps the
   other way round, which would leave the group collinear whenever its first level is absent
   from the training rows.
2. Standardise (ddof = 0): R = Z'Z / n has unit diagonal, the Fisher information of a Gaussian
   linear working model up to scale.
3. sp = spectrum(R, TOL); se_c = contrast_se(R, e_c, TOL), which with a unit diagonal is
   sqrt(VIF) and infinite exactly on a null direction.
4. Column status contrast_status(se_c, inflation_max).
5. Two components are linked when they load on a common null direction, or
   when a pair of their columns has |corr| >= link_corr in pinv(R) (the partial correlation
   |P_ij| / sqrt(P_ii P_jj)) and at least one of the two is WEAKLY_IDENTIFIED. Groups are the
   connected components of the links; a component's status is the worst of its columns.
   "Load on a common null direction" is decided on the orthogonal projector P onto the null
   space, |P_ij| > null_loading, not on the individual basis vectors `spectrum` returns: with
   several independent dependencies that basis is arbitrary and would link unrelated columns.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

import numpy as np

from .framework import TOL, FrozenMap, contrast_se, contrast_status, spectrum
from .types import IdentResult

ORDER = {"IDENTIFIED": 0, "WEAKLY_IDENTIFIED": 1, "NON_IDENTIFIABLE": 2}
ZERO_VARIANCE, REFERENCE = "ZERO_VARIANCE", "REFERENCE"


def analyse(X: np.ndarray, columns: Sequence[str], components: Mapping[str, Sequence[int]],
            onehot: frozenset | set = frozenset(), inflation_max: float = 10.0,
            link_corr: float = 0.9, null_loading: float = 1e-6) -> IdentResult:
    """Identifiability of `components` (name -> column indices into X) on the rows of X."""
    X = np.asarray(X, dtype=np.float64)
    col_status: dict[str, str] = {}
    sqrt_vif: dict[str, float] = {}
    sd = X.std(axis=0)
    owner: dict[int, str] = {}
    for c, cols in components.items():
        for j in cols:
            owner[int(j)] = c
    keep: list[int] = []
    for c, cols in components.items():
        live = [int(j) for j in cols if sd[j] > 0]
        for j in cols:
            if sd[j] <= 0:
                col_status[columns[j]] = ZERO_VARIANCE
        if c in onehot and live:
            col_status[columns[live[0]]] = REFERENCE
            live = live[1:]
        keep.extend(live)
    keep = sorted(keep)
    for j in range(len(columns)):
        sqrt_vif[columns[j]] = math.nan
    nulls: tuple = ()
    if keep:
        Z = (X[:, keep] - X[:, keep].mean(axis=0)) / sd[keep]
        R = Z.T @ Z / len(Z)
        R = 0.5 * (R + R.T)
        sp = spectrum(R, TOL)
        nulls = tuple(np.asarray(v) for v in sp.null_directions)
        se = np.array([contrast_se(R, np.eye(len(keep))[k], TOL) for k in range(len(keep))])
        status = [contrast_status(float(s), inflation_max) for s in se]
        for k, j in enumerate(keep):
            col_status[columns[j]] = status[k]
            sqrt_vif[columns[j]] = float(se[k])
        P = np.linalg.pinv(R, rcond=TOL, hermitian=True)
        d = np.sqrt(np.clip(np.diag(P), 0.0, None))
        with np.errstate(divide="ignore", invalid="ignore"):
            pcorr = np.abs(P) / np.outer(d, d)
        links: set[tuple[str, str]] = set()
        if nulls:
            # The null-space basis from `spectrum` is arbitrary when there are several
            # independent dependencies (one basis vector can mix a = a2 with b = b2). The
            # orthogonal projector onto the null space is basis-free, and block-diagonal over
            # dependencies on disjoint columns, so it links exactly the columns that take part
            # in a common dependency.
            V = np.stack(nulls, axis=1)
            Pn = V @ V.T
            for a_k in range(len(keep)):
                for b_k in range(a_k + 1, len(keep)):
                    ca, cb = owner[keep[a_k]], owner[keep[b_k]]
                    if ca != cb and abs(Pn[a_k, b_k]) > null_loading:
                        links.add(tuple(sorted((ca, cb))))
        for a_k in range(len(keep)):
            for b_k in range(a_k + 1, len(keep)):
                ca, cb = owner[keep[a_k]], owner[keep[b_k]]
                if ca == cb:
                    continue
                weak = "WEAKLY_IDENTIFIED" in (status[a_k], status[b_k])
                if weak and np.isfinite(pcorr[a_k, b_k]) and pcorr[a_k, b_k] >= link_corr:
                    links.add(tuple(sorted((ca, cb))))
    else:
        links = set()
    comp_status = {}
    for c, cols in components.items():
        analysed = [col_status[columns[j]] for j in cols
                    if col_status[columns[j]] in ORDER]
        comp_status[c] = (max(analysed, key=lambda s: ORDER[s]) if analysed
                          else ZERO_VARIANCE)
    groups = _connected(list(components), links)
    return IdentResult(column_status=FrozenMap(col_status), sqrt_vif=FrozenMap(sqrt_vif),
                       component_status=FrozenMap(comp_status), groups=groups,
                       null_directions=nulls)


def _connected(names: list[str], links: set[tuple[str, str]]) -> tuple:
    parent = {n: n for n in names}

    def find(n: str) -> str:
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    for a, b in sorted(links):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb, key=names.index)] = min(ra, rb, key=names.index)
    out: dict[str, list[str]] = {}
    for n in names:
        out.setdefault(find(n), []).append(n)
    return tuple(tuple(g) for g in sorted(out.values(), key=lambda g: names.index(g[0])))
