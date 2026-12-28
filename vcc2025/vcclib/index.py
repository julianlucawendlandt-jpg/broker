"""Layer 2: the cell index — the sort order, the group offsets and the covariate table.

Phase 0 builds this once and every later phase reads it. Cells are sorted by
(target gene, guide, batch), which makes each perturbation's cells one contiguous span, so a
phase slices a perturbation by offset instead of scanning 221k rows. Alongside the order sits
a small dense covariate table, one row per cell: total UMI, genes detected, mitochondrial
fraction, batch, guide and — where it could be computed — cell-cycle phase.

The released training file carries only `target_gene`, `guide_id` and `batch` in `obs`. The
depth and quality covariates the stratification needs are therefore *computed* from the count
matrix in Phase 0's single streaming pass, and recorded in the data report as computed rather
than read. That distinction matters: a covariate this analysis derived is one this analysis
can have derived wrongly.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .errors import DataContractError

#: The covariate columns the index always carries, in the order they are written.
COVARIATES = ("total_umi", "n_genes_detected", "mito_fraction")

#: The optional covariate: present only where cell-cycle scoring could be computed.
CELL_CYCLE = "cell_cycle_phase"


@dataclass(frozen=True)
class Categorical:
    """A per-cell label stored as codes into a level table, in sorted-cell order."""

    name: str
    levels: tuple[str, ...]
    codes: np.ndarray

    def values(self) -> np.ndarray:
        """The labels themselves (allocates; the codes are what the phases use)."""
        return np.asarray(self.levels, dtype=object)[self.codes].astype(str)

    def of(self, positions: Sequence[int]) -> np.ndarray:
        """The codes of the given sorted-order positions."""
        return self.codes[np.asarray(positions, dtype=np.int64)]


@dataclass(frozen=True)
class CellIndex:
    """The persisted order of the cells and the per-cell covariates.

    `permutation[i]` is the row of the *source* file that sits at sorted position `i`.
    `offsets[k]` to `offsets[k + 1]` is the span of `perturbations[k]`.
    """

    perturbations: tuple[str, ...]
    offsets: np.ndarray
    permutation: np.ndarray
    guide: Categorical
    batch: Categorical
    total_umi: np.ndarray
    n_genes_detected: np.ndarray
    mito_fraction: np.ndarray
    cell_cycle_phase: Categorical | None
    control_label: str

    # --- shape -------------------------------------------------------------------------

    @property
    def n_cells(self) -> int:
        return len(self.permutation)

    @property
    def n_perturbations(self) -> int:
        return len(self.perturbations)

    @property
    def control_index(self) -> int:
        """The position of the control pool in `perturbations`."""
        try:
            return self.perturbations.index(self.control_label)
        except ValueError:
            raise DataContractError(
                [f"the control label {self.control_label!r} is not among the perturbations"]
            ) from None

    def counts(self) -> dict[str, int]:
        """Cells per perturbation."""
        sizes = np.diff(self.offsets)
        return dict(zip(self.perturbations, (int(n) for n in sizes), strict=True))

    # --- slicing -----------------------------------------------------------------------

    def positions(self, perturbation: str) -> np.ndarray:
        """The sorted-order positions of a perturbation's cells."""
        try:
            k = self.perturbations.index(perturbation)
        except ValueError:
            raise DataContractError([f"no perturbation {perturbation!r} in the index"]) from None
        return np.arange(int(self.offsets[k]), int(self.offsets[k + 1]), dtype=np.int64)

    def source_rows(self, positions: Sequence[int]) -> np.ndarray:
        """The rows of the *source* file at the given sorted-order positions."""
        return self.permutation[np.asarray(positions, dtype=np.int64)]

    def rows_for(self, positions: Sequence[int], sorted_source: bool) -> np.ndarray:
        """Rows to read for `positions`: the positions themselves when reading the sorted
        copy, the permuted rows when reading the file as distributed."""
        p = np.asarray(positions, dtype=np.int64)
        return p if sorted_source else self.source_rows(p)

    def median_depth(self, perturbation: str) -> float:
        """The median total UMI of a perturbation's cells."""
        p = self.positions(perturbation)
        return float(np.median(self.total_umi[p])) if len(p) else float("nan")

    def guide_count(self, perturbation: str) -> int:
        """How many distinct guides a perturbation's cells carry."""
        p = self.positions(perturbation)
        return len(np.unique(self.guide.codes[p]))

    def batch_count(self, perturbation: str) -> int:
        p = self.positions(perturbation)
        return len(np.unique(self.batch.codes[p]))

    # --- persistence -------------------------------------------------------------------

    def save(self, path: str | Path) -> Path:
        """Write the index as a compressed `.npz`."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "perturbations": np.asarray(self.perturbations, dtype=object).astype(str),
            "offsets": self.offsets, "permutation": self.permutation,
            "guide_levels": np.asarray(self.guide.levels, dtype=object).astype(str),
            "guide_codes": self.guide.codes,
            "batch_levels": np.asarray(self.batch.levels, dtype=object).astype(str),
            "batch_codes": self.batch.codes,
            "total_umi": self.total_umi, "n_genes_detected": self.n_genes_detected,
            "mito_fraction": self.mito_fraction,
            "control_label": np.asarray([self.control_label], dtype=object).astype(str),
        }
        if self.cell_cycle_phase is not None:
            payload["phase_levels"] = np.asarray(self.cell_cycle_phase.levels,
                                                 dtype=object).astype(str)
            payload["phase_codes"] = self.cell_cycle_phase.codes
        tmp = path.with_name(path.name + ".tmp")
        with tmp.open("wb") as handle:        # a path would get ".npz" appended by NumPy
            np.savez_compressed(handle, **payload)
        tmp.replace(path)
        return path

    @classmethod
    def load(cls, path: str | Path) -> CellIndex:
        """Read an index written by `save`."""
        with np.load(Path(path), allow_pickle=False) as loaded:
            phase = None
            if "phase_codes" in loaded:
                phase = Categorical(CELL_CYCLE, tuple(str(v) for v in loaded["phase_levels"]),
                                    np.asarray(loaded["phase_codes"], dtype=np.int32))
            return cls(
                perturbations=tuple(str(v) for v in loaded["perturbations"]),
                offsets=np.asarray(loaded["offsets"], dtype=np.int64),
                permutation=np.asarray(loaded["permutation"], dtype=np.int64),
                guide=Categorical("guide_id", tuple(str(v) for v in loaded["guide_levels"]),
                                  np.asarray(loaded["guide_codes"], dtype=np.int32)),
                batch=Categorical("batch", tuple(str(v) for v in loaded["batch_levels"]),
                                  np.asarray(loaded["batch_codes"], dtype=np.int32)),
                total_umi=np.asarray(loaded["total_umi"], dtype=np.float64),
                n_genes_detected=np.asarray(loaded["n_genes_detected"], dtype=np.int32),
                mito_fraction=np.asarray(loaded["mito_fraction"], dtype=np.float64),
                cell_cycle_phase=phase,
                control_label=str(loaded["control_label"][0]))


def build(target_gene: np.ndarray, guide_id: np.ndarray, batch: np.ndarray,
          total_umi: np.ndarray, n_genes_detected: np.ndarray, mito_fraction: np.ndarray,
          control_label: str, cell_cycle_phase: np.ndarray | None = None) -> CellIndex:
    """Sort the cells by (target gene, guide, batch) and build the index.

    The sort is lexicographic and stable, with the original row number as the last key, so the
    order is a deterministic function of the file and does not depend on the sort algorithm.
    """
    lengths = {len(target_gene), len(guide_id), len(batch), len(total_umi),
               len(n_genes_detected), len(mito_fraction)}
    if len(lengths) != 1:
        raise DataContractError([f"the per-cell arrays have different lengths: "
                                 f"{sorted(lengths)}"])
    n = len(target_gene)
    rows = np.arange(n, dtype=np.int64)
    permutation = np.lexsort((rows, batch, guide_id, target_gene))
    ordered_target = np.asarray(target_gene)[permutation]
    perturbations, starts = np.unique(ordered_target, return_index=True)
    offsets = np.concatenate([np.sort(starts), [n]]).astype(np.int64)
    guide_levels, guide_codes = np.unique(np.asarray(guide_id)[permutation],
                                          return_inverse=True)
    batch_levels, batch_codes = np.unique(np.asarray(batch)[permutation], return_inverse=True)
    phase = None
    if cell_cycle_phase is not None:
        phase_levels, phase_codes = np.unique(np.asarray(cell_cycle_phase)[permutation],
                                              return_inverse=True)
        phase = Categorical(CELL_CYCLE, tuple(str(v) for v in phase_levels),
                            np.asarray(phase_codes, dtype=np.int32).ravel())
    return CellIndex(
        perturbations=tuple(str(v) for v in perturbations), offsets=offsets,
        permutation=permutation.astype(np.int64),
        guide=Categorical("guide_id", tuple(str(v) for v in guide_levels),
                          np.asarray(guide_codes, dtype=np.int32).ravel()),
        batch=Categorical("batch", tuple(str(v) for v in batch_levels),
                          np.asarray(batch_codes, dtype=np.int32).ravel()),
        total_umi=np.asarray(total_umi, dtype=np.float64)[permutation],
        n_genes_detected=np.asarray(n_genes_detected, dtype=np.int32)[permutation],
        mito_fraction=np.asarray(mito_fraction, dtype=np.float64)[permutation],
        cell_cycle_phase=phase, control_label=str(control_label))
