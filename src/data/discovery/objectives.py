"""The discovery loss (discovery modules spec section 4): the cross-replicate log-likelihood gain
per read of a grouping of units over a pooled baseline.

It mirrors the core's semantics without importing the core: reads are multinomial over bins
(the multinomial coefficient left out, as it cancels in a gain), a model is fitted on one
replicate and scored on another, and the gain is summed over units and divided by the reads
scored. A grouping's model gives every unit of a group the group's pooled bin distribution.

`group_gain` is the batched core every score goes through: `cross_rep_gain` builds its cell sums
from explicit groups, the discovery modules from sparse pattern matrices, so both agree to
rounding.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

PSEUDOCOUNT = 0.5


def bin_loglik(counts: np.ndarray, probs: np.ndarray) -> np.ndarray:
    """sum_b c_b log p_b over the last axis (per unit for (n_units, n_bins) counts); probs
    broadcast against counts, e.g. one (n_bins,) row for every unit. A term with c_b = 0 adds 0;
    ValueError where p_b = 0 but c_b > 0."""
    c = np.asarray(counts, dtype=np.float64)
    p = np.broadcast_to(np.asarray(probs, dtype=np.float64), c.shape)
    hit = c > 0
    if (hit & ~(p > 0)).any():
        raise ValueError("a bin with reads has probability 0")
    return (c * np.log(np.where(hit, p, 1.0))).sum(axis=-1)


def _probs(sums: np.ndarray, pseudocount: float) -> np.ndarray:
    """(sums + a) / (total + a * n_bins) along the last axis."""
    with np.errstate(invalid="ignore", divide="ignore"):
        return (sums + pseudocount) / (sums.sum(axis=-1, keepdims=True)
                                       + pseudocount * sums.shape[-1])


def pooled_probs(counts: np.ndarray, groups: np.ndarray | None = None,
                 pseudocount: float = PSEUDOCOUNT) -> np.ndarray:
    """(n_labels, n_bins): per group label (sorted), its units' pooled bin distribution
    (sum c_ub + a) / (sum sum c_ub + a * n_bins); one row for all units if `groups` is None."""
    c = np.asarray(counts, dtype=np.float64)
    if groups is None:
        return _probs(c.sum(axis=0, keepdims=True), pseudocount)
    labels, index = _dense(np.asarray(groups, dtype=np.int64))
    return _probs(_cell_sums(c, index, len(labels)), pseudocount)


def _dense(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(the sorted distinct labels, each element's index among them); np.unique, without
    sorting for small non-negative labels."""
    if len(x) and 0 <= x.min() and x.max() < 4 * len(x):
        present = np.bincount(x) > 0
        labels = np.flatnonzero(present)
        return labels, (np.cumsum(present) - 1)[x]
    return np.unique(x, return_inverse=True)


def _cell_sums(counts: np.ndarray, cell: np.ndarray, n_cells: int) -> np.ndarray:
    """(n_cells, n_bins) reads of the units of each cell."""
    n_bins = counts.shape[1]
    flat = (cell[:, None] * n_bins + np.arange(n_bins)).ravel()
    return np.bincount(flat, weights=np.ascontiguousarray(counts).ravel(),
                       minlength=n_cells * n_bins).reshape(n_cells, n_bins)


def _one_hot(index: np.ndarray) -> np.ndarray:
    index = np.asarray(index, dtype=np.int64)
    out = np.zeros((len(index), int(index.max()) + 1 if len(index) else 0))
    out[np.arange(len(index)), index] = 1.0
    return out


def group_gain(sums: np.ndarray, model_of: np.ndarray, base_of: np.ndarray,
               pseudocount: float = PSEUDOCOUNT) -> tuple[np.ndarray, np.ndarray]:
    """(gain in nats, reads scored), each summed over every ordered pair (r, s), r != s, of
    parts (replicates, or folds of one replicate), with batch shape `...`.

    `sums` (n_parts, ..., n_cells, n_bins) holds the reads of each cell in each part; a cell is
    the units that share a model group (`model_of[cell]`) and a baseline group
    (`base_of[cell]`). Both models are fitted on part r and scored on part s. A model group
    without reads in part r uses its cells' baseline probabilities; a baseline group without
    reads in part r uses the pooled distribution of part r."""
    sums = np.asarray(sums, dtype=np.float64)
    model, base = _one_hot(model_of), _one_hot(base_of)
    gain = np.zeros(sums.shape[1:-2])
    reads = np.zeros(sums.shape[1:-2])
    for r in range(sums.shape[0]):
        train = sums[r]
        model_sums = np.einsum("...cb,cg->...gb", train, model)
        base_sums = np.einsum("...cb,cg->...gb", train, base)
        pooled = _probs(train.sum(axis=-2, keepdims=True), pseudocount)
        base_p = np.where(base_sums.sum(axis=-1, keepdims=True) > 0,
                          _probs(base_sums, pseudocount), pooled)[..., base_of, :]
        model_p = np.where(model_sums.sum(axis=-1, keepdims=True)[..., model_of, :] > 0,
                           _probs(model_sums, pseudocount)[..., model_of, :], base_p)
        for s in range(sums.shape[0]):
            if s != r:
                test = sums[s]
                gain += (bin_loglik(test, model_p) - bin_loglik(test, base_p)).sum(axis=-1)
                reads += test.sum(axis=(-2, -1))
    return gain, reads


@dataclass(frozen=True)
class GainResult:
    gain_per_read: float        # nats; NaN if no read was scored
    n_reads_scored: int
    cross_replicate: bool       # False when only one replicate exists (two folds instead)


def _labels(x: np.ndarray | None, n: int, name: str) -> np.ndarray:
    if x is None:
        return np.zeros(n, dtype=np.int64)
    x = np.asarray(x)
    if x.shape != (n,) or not (np.issubdtype(x.dtype, np.integer) or n == 0):
        raise ValueError(f"{name}: needs one integer label per unit ({n})")
    return x.astype(np.int64)


def cross_rep_gain(counts: np.ndarray, groups: np.ndarray, *,
                   baseline_groups: np.ndarray | None = None,
                   unit_ids: np.ndarray | None = None,
                   pseudocount: float = PSEUDOCOUNT) -> GainResult:
    """The gain per read of grouping units by `groups` over grouping them by `baseline_groups`
    (one group if None), counts (n_replicates, n_units, n_bins). With two or more replicates,
    every ordered replicate pair; with one, two folds by `unit_ids % 2` (unit_ids required),
    each fitted on one and scored on the other. Label -1 in either grouping leaves a unit out."""
    counts = np.asarray(counts)
    if counts.ndim != 3:
        raise ValueError("counts: needs shape (n_replicates, n_units, n_bins)")
    n_reps, n, _ = counts.shape
    model, base = _labels(groups, n, "groups"), _labels(baseline_groups, n, "baseline_groups")
    valid = (model != -1) & (base != -1)
    if not valid.all():
        counts, model, base = counts[:, valid], model[valid], base[valid]
    _, m_index = _dense(model)
    b_labels, b_index = _dense(base)
    width = max(len(b_labels), 1)
    cells, cell = _dense(m_index * width + b_index)
    model_of, base_of = cells // width, cells % width
    if n_reps >= 2:
        parts, cells_of = list(counts), [cell] * n_reps
    else:
        if unit_ids is None:
            raise ValueError("unit_ids: required with one replicate (two folds by id)")
        fold = np.asarray(unit_ids, dtype=np.uint64)[valid] % np.uint64(2)
        parts = [counts[0][fold == f] for f in (0, 1)]
        cells_of = [cell[fold == f] for f in (0, 1)]
    sums = np.stack([_cell_sums(p, c, len(cells))
                     for p, c in zip(parts, cells_of, strict=True)])
    gain, reads = group_gain(sums, model_of, base_of, pseudocount)
    return GainResult(gain_per_read=float(gain / reads) if reads > 0 else float("nan"),
                      n_reads_scored=int(round(float(reads))), cross_replicate=n_reps >= 2)
