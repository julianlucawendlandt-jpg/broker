"""Phase 0's persisted artefacts: the dataclasses every later phase reads.

Separated from `covariates`, which computes them, because these are the *outputs* of the data
contract and the later phases read only outputs. `covariates` streams the matrix and so needs
h5py; Phase 2's attribution and Phase 3's baselines need `Profiles` and nothing else, and
should not have to install an HDF5 library to read a `.npz` of summary statistics.

Each of these is written once by Phase 0 and treated as read-only afterwards. `Profiles` in
particular is the only expression summary any later phase sees: Phase 2 builds its gene features
and its pair block from it, and Phase 3 builds every baseline prediction from it, so if it is
wrong, everything downstream is wrong in the same direction and nothing later would reveal it.
That is why Phase 0 writes it from a full streaming pass rather than from a sample.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

#: A cell is called cycling when the larger of its two centred scores is positive; below that
#: the phase is G1. This is `scanpy.tl.score_genes_cell_cycle`'s own rule.
CYCLING_THRESHOLD = 0.0


@dataclass(frozen=True)
class CellScan:
    """What the first pass measured, one entry per cell in file order."""

    total_umi: np.ndarray
    n_genes_detected: np.ndarray
    mito_fraction: np.ndarray
    gene_total: np.ndarray

    @property
    def n_cells(self) -> int:
        return len(self.total_umi)

    @property
    def median_total(self) -> float:
        positive = self.total_umi[self.total_umi > 0]
        return float(np.median(positive)) if len(positive) else 1.0

    def summary(self) -> dict[str, object]:
        return {"n_cells": self.n_cells, "median_total_umi": self.median_total,
                "total_umi": _quantiles(self.total_umi),
                "n_genes_detected": _quantiles(self.n_genes_detected.astype(np.float64)),
                "mito_fraction": _quantiles(self.mito_fraction)}


@dataclass(frozen=True)
class CycleScores:
    """Per-cell S and G2/M scores, each already corrected by its control set."""

    s_score: np.ndarray
    g2m_score: np.ndarray
    control_genes: tuple[str, ...]

    def phase(self, threshold: float = CYCLING_THRESHOLD) -> np.ndarray:
        """The cell-cycle call per cell: G1 where neither score is positive, else the larger
        of S and G2M."""
        best = np.maximum(self.s_score, self.g2m_score)
        out = np.where(self.s_score >= self.g2m_score, "S", "G2M")
        return np.where(best <= threshold, "G1", out).astype(str)

    def summary(self) -> dict[str, object]:
        return {"phase_counts": value_counts(self.phase()),
                "s_score": _quantiles(self.s_score), "g2m_score": _quantiles(self.g2m_score),
                "n_control_genes": len(self.control_genes)}


@dataclass(frozen=True)
class Profiles:
    """Per-perturbation expression summaries, in normalised log1p units.

    Rows follow `perturbations`; columns follow the file's gene order. `mean` is the pseudobulk
    profile, `variance` the per-gene dispersion over cells, `detection` the share of cells in
    which the gene is detected, and `n_cells` the cells each row was built from.
    """

    perturbations: tuple[str, ...]
    genes: tuple[str, ...]
    mean: np.ndarray
    variance: np.ndarray
    detection: np.ndarray
    n_cells: np.ndarray
    target_sum: float

    def row(self, perturbation: str) -> int:
        return self.perturbations.index(perturbation)

    def profile(self, perturbation: str) -> np.ndarray:
        return self.mean[self.row(perturbation)]

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        with tmp.open("wb") as handle:        # a path would get ".npz" appended by NumPy
            np.savez_compressed(
                handle, perturbations=np.asarray(self.perturbations, dtype=object).astype(str),
                genes=np.asarray(self.genes, dtype=object).astype(str), mean=self.mean,
                variance=self.variance, detection=self.detection, n_cells=self.n_cells,
                target_sum=np.asarray([self.target_sum]))
        tmp.replace(path)
        return path

    @classmethod
    def load(cls, path: str | Path) -> Profiles:
        with np.load(Path(path), allow_pickle=False) as loaded:
            return cls(perturbations=tuple(str(v) for v in loaded["perturbations"]),
                       genes=tuple(str(v) for v in loaded["genes"]),
                       mean=np.asarray(loaded["mean"], dtype=np.float64),
                       variance=np.asarray(loaded["variance"], dtype=np.float64),
                       detection=np.asarray(loaded["detection"], dtype=np.float64),
                       n_cells=np.asarray(loaded["n_cells"], dtype=np.int64),
                       target_sum=float(loaded["target_sum"][0]))

def _quantiles(values: np.ndarray) -> dict[str, float]:
    finite = np.asarray(values, dtype=np.float64)
    finite = finite[np.isfinite(finite)]
    if len(finite) == 0:
        return {}
    keys = ("min", "q05", "q25", "median", "q75", "q95", "max", "mean")
    points = np.quantile(finite, [0.0, 0.05, 0.25, 0.5, 0.75, 0.95, 1.0])
    return dict(zip(keys, [*(float(v) for v in points), float(finite.mean())], strict=True))


def value_counts(values: np.ndarray) -> dict[str, int]:
    names, counts = np.unique(np.asarray(values, dtype=str), return_counts=True)
    return {str(n): int(c) for n, c in zip(names, counts, strict=True)}
