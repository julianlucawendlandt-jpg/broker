"""Layer 2: pseudobulk profiles and effect vectors, for *features* — never for metric values.

The distinction this module exists to keep is worth stating twice: the official scorer computes
its own pseudobulk from the cell-level data it is handed, and every metric value in this
analysis comes from there. What is computed here feeds Phase 2's feature spaces and Phase 3's
in-house baselines — the target gene's own knockdown, a perturbation's effect magnitude, a
readout gene's basal expression, the control-mean prediction. Those are not metrics, and
computing them here does not weaken the rule that metrics come from the scorer.

The normalisation matches what the scorer applies internally — normalise each cell to the
median total count, then log1p — so that an effect size reported as a feature is in the units
the scorer sees. Where it does not match, the mismatch would show up as a feature that predicts
the metric for the wrong reason.
"""
from __future__ import annotations

import numpy as np
from scipy import sparse

from .parallel import check_memory
from .sparsity import assert_sparse

#: Added to a denominator that would otherwise be zero (a cell with no counts at all).
EPSILON = 1e-12


def total_counts(counts: sparse.csr_matrix) -> np.ndarray:
    """Total UMI per cell."""
    matrix = assert_sparse(counts, "pseudobulk.total_counts")
    return np.asarray(matrix.sum(axis=1), dtype=np.float64).ravel()


def genes_detected(counts: sparse.csr_matrix) -> np.ndarray:
    """Genes with a non-zero count per cell."""
    matrix = assert_sparse(counts, "pseudobulk.genes_detected")
    return np.diff(matrix.indptr).astype(np.int64)


def fraction_of(counts: sparse.csr_matrix, gene_mask: np.ndarray) -> np.ndarray:
    """The share of each cell's counts falling on the masked genes (mitochondrial, say)."""
    matrix = assert_sparse(counts, "pseudobulk.fraction_of")
    mask = np.asarray(gene_mask, dtype=bool)
    selected = np.asarray(matrix[:, mask].sum(axis=1), dtype=np.float64).ravel()
    return selected / np.maximum(total_counts(matrix), EPSILON)


def normalise_log1p(counts: sparse.csr_matrix,
                    target_sum: float | None = None) -> sparse.csr_matrix:
    """Each cell scaled to `target_sum` counts, then log1p; sparsity preserved throughout.

    `target_sum` defaults to the median total count of the cells given, which is scanpy's
    default and therefore the scorer's. A caller that needs two matrices in the same units must
    pass the same `target_sum` to both: the median of a subsample is not the median of the
    whole.
    """
    matrix = assert_sparse(counts, "pseudobulk.normalise_log1p").astype(np.float64)
    totals = total_counts(matrix)
    median = float(np.median(totals[totals > 0])) if np.any(totals > 0) else 1.0
    scale = (median if target_sum is None else float(target_sum)) / np.maximum(totals, EPSILON)
    scaled = sparse.diags(scale) @ matrix
    scaled.data = np.log1p(scaled.data)
    check_memory("pseudobulk.normalise_log1p")
    return assert_sparse(scaled, "pseudobulk.normalise_log1p")


def mean_profile(counts: sparse.csr_matrix, target_sum: float | None = None) -> np.ndarray:
    """The mean normalised, log1p expression per gene over the given cells.

    One dense vector of 18k floats per call: that is 145 kB, not a densification.
    """
    matrix = normalise_log1p(counts, target_sum)
    if matrix.shape[0] == 0:
        return np.full(matrix.shape[1], np.nan)
    return np.asarray(matrix.mean(axis=0), dtype=np.float64).ravel()


def detection_rate(counts: sparse.csr_matrix) -> np.ndarray:
    """The share of cells in which each gene is detected."""
    matrix = assert_sparse(counts, "pseudobulk.detection_rate")
    if matrix.shape[0] == 0:
        return np.full(matrix.shape[1], np.nan)
    present = matrix.copy()
    present.data = np.ones_like(present.data)
    return np.asarray(present.mean(axis=0), dtype=np.float64).ravel()


def dispersion(counts: sparse.csr_matrix, target_sum: float | None = None) -> np.ndarray:
    """Per gene, the variance of the normalised log expression over cells.

    Computed as E[x^2] - (E[x])^2 from the sparse matrix, so the dense n x g intermediate a
    `.var(axis=0)` would build is never created.
    """
    matrix = normalise_log1p(counts, target_sum)
    if matrix.shape[0] < 2:
        return np.full(matrix.shape[1], np.nan)
    mean = np.asarray(matrix.mean(axis=0), dtype=np.float64).ravel()
    squared = matrix.copy()
    squared.data = squared.data ** 2
    mean_square = np.asarray(squared.mean(axis=0), dtype=np.float64).ravel()
    return np.maximum(mean_square - mean ** 2, 0.0)


def delta(perturbed: np.ndarray, control: np.ndarray) -> np.ndarray:
    """The effect vector: a perturbation's mean profile minus the control's.

    This is the quantity the challenge metrics are computed from, in the same units, which is
    why Phase 2's "effect magnitude" and "signed effect" outcomes are defined on it.
    """
    return np.asarray(perturbed, dtype=np.float64) - np.asarray(control, dtype=np.float64)


def effect_magnitude(effect: np.ndarray, order: int = 2) -> float:
    """The norm of an effect vector, ignoring genes the profile could not be computed for."""
    values = np.asarray(effect, dtype=np.float64)
    finite = values[np.isfinite(values)]
    return float(np.linalg.norm(finite, ord=order)) if len(finite) else float("nan")


def knockdown_log2_fold_change(target_profile: float, control_profile: float) -> float:
    """The log2 fold change of the target gene's own expression against the control.

    Both arguments are already log1p values, so the difference is a log fold change in the
    natural log and the conversion to log2 is a constant factor. A knockdown that did not work
    and a knockdown that worked without downstream consequence are two different findings, and
    this number is what separates them: collapsing the two is the most likely way for this
    analysis to reach a wrong conclusion.
    """
    if not (np.isfinite(target_profile) and np.isfinite(control_profile)):
        return float("nan")
    return float((target_profile - control_profile) / np.log(2.0))
