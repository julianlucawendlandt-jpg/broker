"""Pair features whose membership comes from the data, not from a list anyone wrote down.

Three kinds, in increasing order of how little is imposed:

1. **Baseline co-expression.** How strongly the measured gene moves with the knocked-out gene
   across the 38,176 *control* cells. The hypothesis is "genes that already travel with this gene
   respond when it is removed". I choose only the cut-off - the top 50, 200, 1,000 - never which
   genes. Controls sit outside both replicate halves, so nothing here has seen the response.

2. **Co-expression modules.** Genes clustered by their baseline co-expression profile, then
   *the measured gene is in the same module as the knocked-out gene*. I choose the number of
   modules; the data chooses their contents.

3. **Blocks.** A set of knockouts and a set of genes that move together, found by alternating
   thresholding on one replicate half and tested on the other. Nothing is imposed but the shape
   of the search: no vocabulary, no annotation, no pre-named groups. This is the only family in
   the study where neither I nor a curator decided which units belong together.

The leakage discipline differs by kind and is recorded per feature. Annotation and co-expression
features have seen neither replicate half, so their gain is averaged over both directions. A block
is derived from half A, so it is scored **A to B only** - fitting its level factors on the half
that produced it and reading the answer off the half that did not.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from .features import Axes, PairFeature, feature

#: Neighbourhood sizes for the co-expression features, as separate hypotheses.
NEIGHBOURHOODS = (50, 200, 1000)

#: Modules to cut the co-expression profiles into.
N_MODULES = 24

#: Alternating-threshold search: how many knockouts and genes a block holds, as (units, genes).
BLOCK_SHAPES = ((10, 100), (25, 250), (50, 500))

#: Steps of the alternation, and how many seeds to start from.
BLOCK_STEPS = 12
BLOCK_SEEDS = 240


@dataclass(frozen=True)
class CoExpression:
    """Pearson correlation of every measured gene with every knocked-out gene, over control
    cells. Rows are units, columns are bins."""

    values: np.ndarray
    n_cells: int
    source: str


def correlation(cross: np.ndarray, sums: np.ndarray, squares: np.ndarray, n: int,
                targets: Sequence[int]) -> np.ndarray:
    """Pearson correlation from streamed moments.

    `cross` is the target-by-gene cross-product, `sums` and `squares` the per-gene first and
    second moments, `n` the cell count. Accumulating moments rather than holding the 38,176 by
    18,080 control matrix is what keeps this inside memory.

    `targets` must be the **gene column positions** of the knocked-out genes, because that is
    what `cross`'s rows are: row `i` holds the cross-product of gene `targets[i]` against every
    gene, so its mean and standard deviation have to be read from the same place. Passing
    `range(len(targets))` instead divides each covariance by an unrelated gene's standard
    deviation and the result is not a correlation at all.
    """
    mean = sums / max(n, 1)
    variance = np.maximum(squares / max(n, 1) - mean ** 2, 0.0)
    sd = np.sqrt(variance)
    rows = np.asarray(list(targets), dtype=np.int64)
    covariance = cross / max(n, 1) - np.outer(mean[rows], mean)
    scale = np.outer(sd[rows], sd)
    found = np.where(scale > 0, np.divide(covariance, np.where(scale > 0, scale, 1.0)), 0.0)
    return np.clip(found, -1.0, 1.0)


def neighbourhood_features(axes: Axes, coexpression: CoExpression,
                           sizes: Sequence[int] = NEIGHBOURHOODS) -> list[PairFeature]:
    """*The measured gene is one of the N most co-expressed with the knocked-out gene.*

    Both tails are asked separately: a gene that moves with the target at baseline and a gene that
    moves against it are different hypotheses, and pooling them would let one cancel the other.
    """
    out: list[PairFeature] = []
    values = coexpression.values
    for size in sizes:
        if size >= axes.n_bins:
            continue
        for tail, sign in (("with", 1.0), ("against", -1.0)):
            rows = axes.empty()
            for unit in range(axes.n_units):
                scored = sign * values[unit]
                rows[unit] = np.argpartition(-scored, size)[:size].tolist()
            out.append(feature(
                f"coexpressed_{tail}_top{size}", "baseline co-expression",
                f"the measured gene is among the {size} genes most co-expressed {tail} the "
                f"knocked-out gene across {coexpression.n_cells} control cells "
                f"({coexpression.source}); membership is set by the data, the cut-off by hand",
                rows))
    return out


def modules_of(values: np.ndarray, n_modules: int, rng: np.random.Generator,
               iterations: int = 40) -> np.ndarray:
    """Each gene's module, from k-means on its co-expression profile across the knockouts.

    k-means++ seeding and a fixed iteration count, so the result depends only on the generator
    the caller passes in.
    """
    points = np.ascontiguousarray(values.T)                       # (n_bins, n_units)
    points = points - points.mean(axis=1, keepdims=True)
    norms = np.linalg.norm(points, axis=1, keepdims=True)
    points = np.divide(points, np.where(norms > 0, norms, 1.0))
    centres = [points[rng.integers(len(points))]]
    for _ in range(1, n_modules):
        far = np.min(np.stack([((points - c) ** 2).sum(axis=1) for c in centres]), axis=0)
        total = far.sum()
        pick = rng.choice(len(points), p=far / total) if total > 0 else rng.integers(len(points))
        centres.append(points[pick])
    middle = np.stack(centres)
    labels = np.zeros(len(points), dtype=np.int64)
    for _ in range(iterations):
        distance = ((points[:, None, :] - middle[None, :, :]) ** 2).sum(axis=2) \
            if len(points) * n_modules < 4_000_000 else _blocked_distance(points, middle)
        labels = np.argmin(distance, axis=1)
        for module in range(n_modules):
            rows = labels == module
            if rows.any():
                middle[module] = points[rows].mean(axis=0)
    return labels


def module_features(axes: Axes, labels: np.ndarray, n_modules: int,
                    source: str) -> list[PairFeature]:
    """*The measured gene is in the same co-expression module as the knocked-out gene.*"""
    at = axes.bins_of()
    module_of_gene = {gene: int(labels[bins[0]]) for gene, bins in at.items() if bins}
    members: dict[int, list[int]] = {}
    for position, module in enumerate(labels):
        members.setdefault(int(module), []).append(position)
    rows = axes.empty()
    for unit, target in enumerate(axes.targets):
        module = module_of_gene.get(target)
        if module is not None:
            rows[unit] = members.get(module, [])
    return [feature("same_coexpression_module", "co-expression module",
                    f"the measured gene falls in the same one of {n_modules} baseline "
                    f"co-expression modules as the knocked-out gene ({source}); the modules are "
                    f"k-means on control-cell co-expression, so their contents are the data's",
                    rows)]


def deviation_of(counts: np.ndarray, pseudocount: float = 0.5) -> np.ndarray:
    """The log ratio of observed to pooled share, per (unit, bin): the thing a block looks for."""
    totals = counts.sum(axis=0) + pseudocount
    shares = totals / totals.sum()
    depth = counts.sum(axis=1, keepdims=True)
    expected = np.maximum(depth * shares[None, :], pseudocount)
    return np.log(np.maximum(counts + pseudocount, pseudocount) / expected)


def blocks(deviation: np.ndarray, rng: np.random.Generator, *,
           shapes: Sequence[tuple[int, int]] = BLOCK_SHAPES, seeds: int = BLOCK_SEEDS,
           steps: int = BLOCK_STEPS) -> list[tuple[np.ndarray, np.ndarray, float, str]]:
    """(knockouts, genes, mean deviation, which tail) for each block the search settles on.

    Alternating thresholding: from a random gene, take the knockouts that deviate most over the
    current gene set, then the genes that deviate most over that knockout set, and repeat. It is
    the oldest biclustering idea there is and it needs no vocabulary - the only thing fixed in
    advance is how many rows and columns a block holds.

    Both tails are searched. Blocks that settle on the same gene set are returned once.
    """
    found: dict[tuple[int, ...], tuple[np.ndarray, np.ndarray, float, str]] = {}
    n_units, n_bins = deviation.shape
    for tail, sign in (("up", 1.0), ("down", -1.0)):
        signed = sign * deviation
        for n_block_units, n_block_genes in shapes:
            if n_block_units >= n_units or n_block_genes >= n_bins:
                continue
            for _ in range(seeds):
                genes = np.array([rng.integers(n_bins)])
                units = np.array([], dtype=np.int64)
                for _ in range(steps):
                    by_unit = signed[:, genes].mean(axis=1)
                    units = np.argpartition(-by_unit, n_block_units)[:n_block_units]
                    by_gene = signed[units].mean(axis=0)
                    fresh = np.argpartition(-by_gene, n_block_genes)[:n_block_genes]
                    if len(fresh) == len(genes) and np.array_equal(np.sort(fresh),
                                                                   np.sort(genes)):
                        genes = fresh
                        break
                    genes = fresh
                if not len(units):
                    continue
                key = tuple(sorted(genes.tolist()))
                if key not in found:
                    score = float(signed[np.ix_(units, genes)].mean())
                    found[key] = (np.sort(units), np.sort(genes), score, tail)
    return sorted(found.values(), key=lambda row: -row[2])


def block_features(axes: Axes, discovered: Sequence[tuple[np.ndarray, np.ndarray, float, str]],
                   replicate: str, limit: int) -> list[PairFeature]:
    """One feature per block: *this knockout is in the block and this gene is in the block*."""
    out = []
    for index, (units, genes, score, tail) in enumerate(discovered[:limit]):
        rows = axes.empty()
        for unit in units:
            rows[int(unit)] = genes.tolist()
        out.append(feature(
            f"block_{tail}_{index:03d}", "discovered block",
            f"a block of {len(units)} knockouts and {len(genes)} genes that move {tail} together, "
            f"found by alternating thresholding on replicate {replicate} with mean deviation "
            f"{score:.3f}; neither axis was named in advance", rows))
    return out


def _blocked_distance(points: np.ndarray, middle: np.ndarray) -> np.ndarray:
    out = np.empty((len(points), len(middle)))
    step = max(1, 4_000_000 // max(len(middle), 1))
    for start in range(0, len(points), step):
        chunk = points[start:start + step]
        out[start:start + step] = ((chunk[:, None, :] - middle[None, :, :]) ** 2).sum(axis=2)
    return out
