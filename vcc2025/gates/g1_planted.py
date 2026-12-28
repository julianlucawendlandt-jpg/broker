"""G1 — planted truth: does the ceiling track a reliability that is known by construction?

Control cells only are partitioned into synthetic perturbations of realistic size, and a known
delta vector of controlled magnitude and sparsity is injected into one arm. Phase 1 then runs
unchanged. Two things must hold:

* the estimated ceiling must track the injected reliability — a larger planted effect against
  the same noise must give a higher ceiling, monotonically;
* `n80` must predict the subsample level at which detection actually occurs.

Using control cells for both arms is what makes the test sharp: the two arms differ *only* by
the injected effect, so any ceiling the analysis reports above the null is either the injected
effect or a bug. The injection is multiplicative on counts and is applied before any
normalisation, so it enters the scorer by the same door a real effect does.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from scipy import sparse

from vcclib.seeds import SeedPath
from vcclib.sparsity import assert_sparse

#: Injected effect sizes, as a log2 fold change applied to the affected genes.
DEFAULT_MAGNITUDES = (0.0, 0.25, 0.5, 1.0, 2.0)

#: Share of genes an injected effect touches.
DEFAULT_SPARSITY = 0.02


@dataclass(frozen=True)
class Plant:
    """One synthetic perturbation: which cells, which genes move, and by how much."""

    name: str
    cells: np.ndarray
    genes: np.ndarray
    log2_fold_change: float
    sparsity: float

    @property
    def is_null(self) -> bool:
        """Whether this plant injects nothing, which is what gate G2 is built from."""
        return self.log2_fold_change == 0.0 or len(self.genes) == 0

    def as_dict(self) -> dict[str, object]:
        return {"synthetic_perturbation": self.name, "n_cells": len(self.cells),
                "n_genes_moved": len(self.genes),
                "log2_fold_change": self.log2_fold_change, "sparsity": self.sparsity}


def partition(control_cells: Sequence[int], sizes: Sequence[int],
              seed_path: SeedPath) -> dict[str, np.ndarray]:
    """Deal the control cells into synthetic perturbations of the given sizes.

    The cells are dealt without replacement, so the synthetic perturbations are disjoint and no
    cell's counts appear in two of them — the same independence the real split relies on.
    Whatever is left over becomes the synthetic control pool, under the key "non-targeting".
    """
    cells = np.asarray(control_cells, dtype=np.int64)
    order = seed_path.generator().permutation(len(cells))
    shuffled = cells[order]
    out: dict[str, np.ndarray] = {}
    cursor = 0
    for position, size in enumerate(sizes):
        size = int(size)
        if cursor + size > len(shuffled):
            break
        out[f"SYN{position:03d}"] = np.sort(shuffled[cursor:cursor + size])
        cursor += size
    out["non-targeting"] = np.sort(shuffled[cursor:])
    return out


def plants(groups: dict[str, np.ndarray], n_genes: int, magnitudes: Sequence[float],
           sparsity: float, seed_path: SeedPath) -> list[Plant]:
    """Assign each synthetic perturbation an injected effect, cycling through `magnitudes`.

    Cycling rather than sampling, so that every magnitude is represented at every size and the
    monotonicity check is not confounded by which perturbations happened to draw which effect.
    """
    names = sorted(n for n in groups if n != "non-targeting")
    out: list[Plant] = []
    for position, name in enumerate(names):
        magnitude = float(magnitudes[position % len(magnitudes)])
        generator = seed_path.then(pert=name).generator()
        count = max(1, round(sparsity * n_genes)) if magnitude != 0.0 else 0
        genes = (np.sort(generator.choice(n_genes, size=count, replace=False)) if count
                 else np.zeros(0, dtype=np.int64))
        out.append(Plant(name=name, cells=groups[name], genes=genes,
                         log2_fold_change=magnitude, sparsity=sparsity if count else 0.0))
    return out


def inject(counts: sparse.csr_matrix, rows: Sequence[int], genes: Sequence[int],
           log2_fold_change: float, seed_path: SeedPath) -> sparse.csr_matrix:
    """Multiply the given rows' counts on the given genes by 2 ** log2_fold_change.

    Counts stay integers: the scaled value is split into its floor plus a Bernoulli draw on the
    remainder, so the result is still a count matrix and the scorer's integrality check — and
    its normalisation path — sees exactly what it sees for real data. Applied before any
    normalisation, so the injected effect enters by the same door a real one does.

    An effect is injected only where a count is already non-zero. Multiplying a structural zero
    is undefined, and inventing counts where the experiment detected none would plant a signal
    no real perturbation could produce.
    """
    matrix = assert_sparse(counts, "g1_planted.inject").copy().astype(np.float64)
    if log2_fold_change == 0.0 or len(genes) == 0 or len(rows) == 0:
        return assert_sparse(matrix, "g1_planted.inject")
    factor = 2.0 ** float(log2_fold_change)
    gene_set = np.zeros(matrix.shape[1], dtype=bool)
    gene_set[np.asarray(genes, dtype=np.int64)] = True
    generator = seed_path.generator()
    for row in np.asarray(rows, dtype=np.int64):
        start, stop = matrix.indptr[row], matrix.indptr[row + 1]
        touched = gene_set[matrix.indices[start:stop]]
        if not touched.any():
            continue
        scaled = matrix.data[start:stop][touched] * factor
        floor = np.floor(scaled)
        matrix.data[start:stop] = _write_back(matrix.data[start:stop], touched,
                                              floor + (generator.random(len(scaled))
                                                       < (scaled - floor)))
    matrix.eliminate_zeros()
    return assert_sparse(matrix, "g1_planted.inject")


def _write_back(data: np.ndarray, mask: np.ndarray, values: np.ndarray) -> np.ndarray:
    out = np.array(data, copy=True)
    out[mask] = values
    return out


def monotonicity(by_magnitude: dict[float, float]) -> dict[str, object]:
    """Whether the measured ceiling rises with the injected effect, as G1 requires.

    Reported rather than asserted: the gate's verdict and the numbers behind it both belong in
    the output, so a reader can see *how* monotone the relationship is and not only that a
    threshold was met.
    """
    magnitudes = np.array(sorted(by_magnitude), dtype=np.float64)
    values = np.array([by_magnitude[m] for m in magnitudes], dtype=np.float64)
    keep = np.isfinite(values)
    magnitudes, values = magnitudes[keep], values[keep]
    if len(values) < 2:
        return {"monotone": False, "reason": "fewer than two magnitudes produced a value",
                "n": len(values)}
    differences = np.diff(values)
    return {"monotone": bool(np.all(differences >= -1e-9)), "n": len(values),
            "magnitudes": magnitudes.tolist(), "ceilings": values.tolist(),
            "smallest_step": float(differences.min()),
            "spearman": float(_spearman(magnitudes, values))}


def _spearman(x: np.ndarray, y: np.ndarray) -> float:
    """Spearman correlation, by Pearson on the ranks."""
    rx = np.argsort(np.argsort(x)).astype(np.float64)
    ry = np.argsort(np.argsort(y)).astype(np.float64)
    if np.std(rx) == 0 or np.std(ry) == 0:
        return float("nan")
    return float(np.corrcoef(rx, ry)[0, 1])
