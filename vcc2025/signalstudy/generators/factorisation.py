"""Matrix factorisation: quantile bands of a component's loadings.

The only family here that can surface structure corresponding to no annotation anyone holds. A
non-negative factorisation of the perturbations' deviations from the pooled profile gives each
perturbation a loading on each component; a candidate is one quantile band of one component's
loadings.

**Where the basis comes from, and what is still circular.** The basis is fitted on replicate 0
and the loadings that define the groupings are then measured on replicate 1, as specified: a
factorisation fitted on both halves would group perturbations partly by noise the two halves
share, and that grouping would predict both halves. One asymmetry survives even so. The
objective scores both ordered replicate pairs, so the direction that fits on replicate 1 scores
a grouping that was read off replicate 1. Factorisation candidates are therefore the one family
whose gain is not fully out of sample, and the report marks them. Stability across subsamples is
what the selection rests on instead.

The deviation matrix is made non-negative by splitting each ratio into its upward and downward
part and placing them side by side, so a component may describe genes going down as readily as
up. Genes are restricted to the most abundant `factor_genes`, because a component fitted on the
long tail of near-zero bins describes sampling noise.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import numpy as np

from . import Context, Proposal

NAME = "factor"

#: Multiplicative-update iterations. The factorisation is a candidate generator, not a result,
#: so it needs to be stable and cheap rather than converged to machine precision.
ITERATIONS = 120
EPSILON = 1e-10


def deviation_matrix(profiles: np.ndarray, genes: np.ndarray) -> np.ndarray:
    """The non-negative deviation of each unit from the pooled profile, over `genes`.

    `[relu(r - 1) | relu(1 - r)]` where `r` is the unit's share of a bin over the pooled share:
    the left block is what the perturbation raises, the right block what it lowers, and both are
    non-negative, which is what a non-negative factorisation needs.
    """
    part = profiles[:, genes]
    pooled = part.sum(axis=0)
    pooled = pooled / max(pooled.sum(), EPSILON)
    ratio = part / np.maximum(pooled[None, :], EPSILON)
    ratio = ratio / np.maximum(ratio.mean(axis=1, keepdims=True), EPSILON)
    return np.concatenate([np.maximum(ratio - 1.0, 0.0), np.maximum(1.0 - ratio, 0.0)], axis=1)


def abundant_genes(context: Context, n_genes: int) -> np.ndarray:
    """The `n_genes` bins with the most pooled reads, in bin order.

    Ordered by bin rather than by abundance so that the basis's columns do not depend on ties in
    the read counts.
    """
    pooled = np.asarray(context.counts.sum(axis=(0, 1)), dtype=np.float64)
    wanted = min(int(n_genes), len(pooled))
    top = np.argpartition(-pooled, wanted - 1)[:wanted] if wanted < len(pooled) else np.arange(
        len(pooled))
    return np.sort(top)


def factorise(matrix: np.ndarray, k: int, rng: np.random.Generator,
              iterations: int = ITERATIONS) -> tuple[np.ndarray, np.ndarray]:
    """(loadings (units, k), basis (k, bins)) by multiplicative updates on the Frobenius loss.

    Written out rather than taken from a library: it is twenty lines, it adds no dependency to a
    package whose whole point is auditability, and the initialisation has to be drawn from the
    generator the orchestrator handed in, so that a subsample's factorisation is reproducible
    from the run's seed alone.
    """
    n, m = matrix.shape
    scale = float(np.sqrt(max(matrix.mean(), EPSILON) / max(k, 1)))
    loadings = np.abs(rng.normal(scale=scale, size=(n, k))) + EPSILON
    basis = np.abs(rng.normal(scale=scale, size=(k, m))) + EPSILON
    for _ in range(int(iterations)):
        basis *= (loadings.T @ matrix) / np.maximum(loadings.T @ loadings @ basis, EPSILON)
        loadings *= (matrix @ basis.T) / np.maximum(loadings @ basis @ basis.T, EPSILON)
    return loadings, basis


def project(matrix: np.ndarray, basis: np.ndarray,
            iterations: int = ITERATIONS) -> np.ndarray:
    """The loadings of `matrix` on a basis that is held fixed: the second replicate's reading of
    a component the first replicate defined."""
    n, k = matrix.shape[0], basis.shape[0]
    loadings = np.full((n, k), float(np.sqrt(max(matrix.mean(), EPSILON) / max(k, 1))))
    for _ in range(int(iterations)):
        loadings *= (matrix @ basis.T) / np.maximum(loadings @ basis @ basis.T, EPSILON)
    return loadings


def bands_of(values: np.ndarray, n_bands: int, min_side: int) -> list[tuple[int, np.ndarray]]:
    """(band index, the units in it) for each quantile band holding enough units on both sides.

    Ties are what make this fiddly: a component on which most units load zero has no quartiles,
    only a zero band and a positive one, and `np.unique` on the edges is what produces that
    instead of three empty bands.
    """
    edges = np.unique(np.quantile(values, np.linspace(0.0, 1.0, int(n_bands) + 1)[1:-1]))
    labels = np.searchsorted(edges, values, side="right")
    out = []
    for band in range(int(labels.max()) + 1):
        members = np.flatnonzero(labels == band)
        if min(len(members), len(values) - len(members)) >= min_side:
            out.append((band, members))
    return out


class FactorisationModule:
    """Non-negative factorisation of the deviation matrix; one proposal per component band."""

    name = NAME

    def generate(self, context: Context, params: Mapping[str, Any], budget: Any,
                 rng: np.random.Generator) -> list[Proposal]:
        k = max(int(params.get("n_components", 6)), 1)
        n_bands = max(int(params.get("component_bands", 4)), 2)
        min_side = int(params.get("min_support", 10))
        if context.n_units < k + min_side:
            return []
        genes = abundant_genes(context, int(params.get("factor_genes", 2000)))
        budget.check()
        fitted = deviation_matrix(context.profiles(0), genes)
        _, basis = factorise(fitted, k, rng)
        budget.check()
        loadings = project(deviation_matrix(context.profiles(1), genes), basis)
        out: list[Proposal] = []
        for component in range(k):
            values = loadings[:, component]
            if np.allclose(values, values[0]):
                continue
            for band, members in bands_of(values, n_bands, min_side):
                out.append(Proposal(
                    family=NAME, label=f"factor {component + 1} loading band {band + 1}",
                    members=members,
                    detail=(f"band {band + 1} of {n_bands} of component {component + 1} of a "
                            f"{k}-component non-negative factorisation; basis fitted on "
                            f"half_a over {len(genes)} abundant genes, loadings measured on "
                            "half_b")))
        return out
