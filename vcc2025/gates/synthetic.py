"""Build the planted-truth dataset that gates G1 and G2 run Phase 1 against, unchanged.

Control cells only, dealt into synthetic perturbations of realistic size, with a known delta
vector injected into one arm. The result is written as an h5ad with the same `obs` columns the
real file has, so Phase 0's index builder and Phase 1's arena read it by exactly the same code
path as the real data. "Phase 1 runs unchanged" is a requirement of the gate, and the only way
to be sure of it is to hand Phase 1 something it cannot tell apart.

G1 and G2 differ in one argument. G1 injects a range of magnitudes and asks whether the measured
ceiling tracks them; G2 injects nothing and asks whether the measurability test still rejects at
5 %. Everything else — the partition, the guides, the batches, the depths — is shared, so a
difference between the two gates is the injection and nothing else.

The synthetic cells keep their real `guide_id` and `batch`, so the stratification the split
performs is the stratification it would perform on real data. Dealing cells at random across
batches is what makes G2 sharp: if the split's stratification were incomplete, the batch
composition of the two halves would differ and the test would reject too often.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from vcclib.adata import open_h5ad, read_obs_column, read_rows, var_names
from vcclib.index import CellIndex
from vcclib.seeds import SeedPath
from vcclib.sparsity import assert_sparse

from . import g1_planted

#: Cells per synthetic perturbation, cycling, so the gate covers a realistic size range.
DEFAULT_SIZES = (100, 200, 400, 800)


@dataclass(frozen=True)
class Synthetic:
    """A written planted-truth dataset and the plants it holds."""

    path: Path
    plants: tuple[g1_planted.Plant, ...]
    n_cells: int
    n_control_cells: int

    def by_magnitude(self) -> dict[float, list[str]]:
        """{injected log2 fold change: the synthetic perturbations carrying it}."""
        out: dict[float, list[str]] = {}
        for plant in self.plants:
            out.setdefault(plant.log2_fold_change, []).append(plant.name)
        return {k: sorted(v) for k, v in sorted(out.items())}

    def as_dict(self) -> dict[str, object]:
        return {"path": str(self.path), "n_cells": self.n_cells,
                "n_control_cells": self.n_control_cells,
                "n_synthetic_perturbations": len(self.plants),
                "by_magnitude": {str(k): v for k, v in self.by_magnitude().items()},
                "plants": [p.as_dict() for p in self.plants]}


def build(source: str | Path, index: CellIndex, destination: str | Path,
          seed_path: SeedPath, n_perturbations: int = 20,
          sizes: Sequence[int] = DEFAULT_SIZES,
          magnitudes: Sequence[float] = g1_planted.DEFAULT_MAGNITUDES,
          sparsity: float = g1_planted.DEFAULT_SPARSITY,
          sorted_source: bool = False) -> Synthetic:
    """Write the planted-truth h5ad and return what was planted in it.

    `magnitudes` of `(0.0,)` makes the G2 construction: the same partition with nothing
    injected.
    """
    import anndata as ad
    import pandas as pd

    control_positions = index.positions(index.control_label)
    rows = index.rows_for(control_positions, sorted_source)
    with open_h5ad(source) as handle:
        genes = var_names(handle)
        counts = read_rows(handle, rows)
        guides = read_obs_column(handle, "guide_id")[np.asarray(rows)]
        batches = read_obs_column(handle, "batch")[np.asarray(rows)]
    counts = assert_sparse(counts, "synthetic.build")
    local = np.arange(counts.shape[0], dtype=np.int64)
    groups = g1_planted.partition(local, [sizes[i % len(sizes)]
                                          for i in range(int(n_perturbations))],
                                 seed_path.then(part="partition"))
    plants = g1_planted.plants(groups, len(genes), magnitudes, sparsity,
                               seed_path.then(part="plants"))
    for plant in plants:
        if plant.is_null:
            continue
        counts = g1_planted.inject(counts, plant.cells, plant.genes, plant.log2_fold_change,
                                   seed_path.then(part="inject", pert=plant.name))
    labels = np.full(counts.shape[0], index.control_label, dtype=object)
    for name, cells in groups.items():
        labels[cells] = name
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    adata = ad.AnnData(
        X=assert_sparse(counts, "synthetic.build").astype(np.float32),
        obs=pd.DataFrame({"target_gene": pd.Categorical(labels.astype(str)),
                          "guide_id": pd.Categorical(guides.astype(str)),
                          "batch": pd.Categorical(batches.astype(str))},
                         index=pd.Index([f"syn{i:07d}" for i in range(counts.shape[0])])),
        var=pd.DataFrame(index=pd.Index(genes)))
    adata.write_h5ad(destination, compression=None)
    return Synthetic(path=destination, plants=tuple(plants), n_cells=int(counts.shape[0]),
                     n_control_cells=len(groups[index.control_label]))


def index_for(path: str | Path, control_label: str) -> CellIndex:
    """A cell index over a synthetic dataset, built by the same code as the real one.

    The covariates come from the synthetic matrix itself rather than from Phase 0's tables,
    because the injection changed the counts and therefore the depths; using the originals
    would stratify the split on depths the synthetic cells no longer have.
    """
    from phase0_contract.covariates import mito_mask
    from vcclib import index as cellindex
    from vcclib.pseudobulk import fraction_of, genes_detected, total_counts

    with open_h5ad(path) as handle:
        genes = var_names(handle)
        targets = read_obs_column(handle, "target_gene")
        guides = read_obs_column(handle, "guide_id")
        batches = read_obs_column(handle, "batch")
        matrix = read_rows(handle, np.arange(len(targets)))
    matrix = assert_sparse(matrix, "synthetic.index_for")
    return cellindex.build(
        target_gene=targets, guide_id=guides, batch=batches,
        total_umi=total_counts(matrix), n_genes_detected=genes_detected(matrix),
        mito_fraction=fraction_of(matrix, mito_mask(genes)), control_label=control_label)
