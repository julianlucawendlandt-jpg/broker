"""Injected components (SPEC 4.1): exact ground truth for redundancy and irrelevance.

Redundant: r1 is an exact copy of a source column; r2 = rho2 x~ + sqrt(1 - rho2^2) e and
r3 = rho3 x~ + sqrt(1 - rho3^2) e, x~ a different standardized source column for each, e an
independent standard normal per copy. Null (real-data tasks): copies of randomly chosen native
numeric columns, permuted over all rows. Every choice is drawn from the generator it is given,
`derive(root, "inject", task, stage, r)`.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

ROW_CHUNK = 65_536


@dataclass(frozen=True)
class Plan:
    """What to inject. sources: fixed copy sources (T1, T2: z01, z02, z03), or None to draw
    them from `candidates`. n_null: permuted null copies drawn from `candidates`."""
    exact: int
    rho: tuple
    n_null: int
    candidates: tuple
    sources: tuple | None = None


def copy_tag(rho: float | None) -> str:
    return "COPY_EXACT" if rho is None else "COPY_" + repr(float(rho)).replace(".", "")


def add_components(X: np.ndarray, columns: tuple[str, ...], plan: Plan,
                   gen: np.random.Generator, rows: np.ndarray | None = None
                   ) -> tuple[np.ndarray, tuple[str, ...], dict[str, tuple[str, ...]],
                              dict[str, str], dict[str, str]]:
    """(X, columns, components, tags, sources) with the new columns appended. components and tags
    cover only the injected components; sources maps each injected component to the column it
    copies. Every new column is computed over all rows of X; with `rows`, only those rows are
    returned (the same values as slicing the full result, without building it: covtype's full
    matrix with its injected columns is about 290 MB)."""
    n_copies = plan.exact + len(plan.rho)
    pool = list(plan.candidates)
    if plan.sources is not None:
        if len(plan.sources) != n_copies:
            raise ValueError(f"{len(plan.sources)} copy sources for {n_copies} copies")
        copy_sources = list(plan.sources)
    else:
        if n_copies > len(pool):
            raise ValueError(f"{n_copies} copy sources wanted, {len(pool)} candidates")
        copy_sources = [pool[i] for i in gen.choice(len(pool), size=n_copies, replace=False)]
    if plan.n_null > len(pool):
        raise ValueError(f"{plan.n_null} nulls wanted, {len(pool)} candidates")
    null_sources = ([pool[i] for i in gen.choice(len(pool), size=plan.n_null, replace=False)]
                    if plan.n_null else [])
    index = {c: j for j, c in enumerate(columns)}
    new_cols, names, comps, tags, sources = [], [], {}, {}, {}
    rhos: list[float | None] = [None] * plan.exact + list(plan.rho)
    for k, (src, rho) in enumerate(zip(copy_sources, rhos, strict=True)):
        x = X[:, index[src]]
        if rho is None:
            v = x.copy()
        else:
            sd = x.std()
            xs = (x - x.mean()) / (sd if sd > 0 else 1.0)
            v = rho * xs + np.sqrt(1.0 - rho * rho) * gen.standard_normal(len(x))
        name = f"r{k + 1}"
        new_cols.append(v)
        names.append(name)
        comps[name], tags[name], sources[name] = (name,), copy_tag(rho), src
    for k, src in enumerate(null_sources):
        name = f"n{k + 1}"
        new_cols.append(gen.permutation(X[:, index[src]]))
        names.append(name)
        comps[name], tags[name], sources[name] = (name,), "NULL", src
    names_out = tuple(columns) + tuple(names)
    if rows is not None:
        # One output array, filled in row chunks: no full-size intermediate copy.
        p = X.shape[1]
        out = np.empty((len(rows), p + len(new_cols)), dtype=np.result_type(X, *new_cols))
        for i in range(0, len(rows), ROW_CHUNK):
            out[i:i + ROW_CHUNK, :p] = X[rows[i:i + ROW_CHUNK]]
        for j, v in enumerate(new_cols):
            out[:, p + j] = v[rows]
        return out, names_out, comps, tags, sources
    if new_cols:
        X = np.column_stack([X] + new_cols)
    return X, names_out, comps, tags, sources
