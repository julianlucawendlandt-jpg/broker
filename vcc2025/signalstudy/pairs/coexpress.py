"""Baseline co-expression with each knocked-out gene, streamed from the control cells.

The 38,176 control cells are not in either replicate half - the halves split the *perturbed*
cells - so a feature built here has seen nothing of the response it is later used to predict. That
is what makes co-expression an honest pair feature rather than a restatement of the answer.

The control matrix is 38,176 by 18,080 and is never held at once. Only the moments are
accumulated: a per-gene sum, a per-gene sum of squares and the cross-product of the knocked-out
genes' columns against all genes, which is 145 by 18,080.
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
from scipy import sparse

from vcclib import adata, pseudobulk
from vcclib.index import CellIndex

from .discovered import CoExpression, correlation

#: Control cells read at a time. Kept small on purpose: the framework holds the whole process
#: under a 3,000 MiB resident cap, and a block of 4,096 cells densified over 18,080 genes is
#: 592 MiB on its own. Nothing here is densified any more, but the block still bounds the peak.
BLOCK = 2048


def build(handle: Any, index: CellIndex, genes: list[str], targets: list[str],
          say: Callable[[str], None]) -> CoExpression:
    """Correlation of every measured gene with every knocked-out gene, over the control cells."""
    at = {gene: position for position, gene in enumerate(genes)}
    missing = [t for t in targets if t not in at]
    if missing:
        raise KeyError(f"{len(missing)} knocked-out genes are not in the var index, first "
                       f"{missing[0]!r}; co-expression needs the target's own column")
    columns = [at[t] for t in targets]
    rows = index.rows_for(index.positions(index.control_label), True)
    totals = index.total_umi[index.positions(index.control_label)]
    target_sum = float(np.median(totals[totals > 0])) if np.any(totals > 0) else 1.0
    sums = np.zeros(len(genes))
    squares = np.zeros(len(genes))
    cross = np.zeros((len(columns), len(genes)))
    # Picking the knocked-out genes' columns as a sparse matrix product keeps the whole pass
    # sparse: `picked` is (cells x targets) and the cross-product lands straight in `cross`.
    selector = sparse.csr_matrix(
        (np.ones(len(columns)), (np.asarray(columns), np.arange(len(columns)))),
        shape=(len(genes), len(columns)))
    for start in range(0, len(rows), BLOCK):
        block = adata.read_rows(handle, rows[start:start + BLOCK])
        scaled = pseudobulk.normalise_log1p(block, target_sum).tocsr()
        sums += np.asarray(scaled.sum(axis=0), dtype=np.float64).ravel()
        squared = scaled.copy()
        squared.data = squared.data ** 2
        squares += np.asarray(squared.sum(axis=0), dtype=np.float64).ravel()
        del squared
        picked = (scaled @ selector).tocsr()
        cross += np.asarray((picked.T @ scaled).todense(), dtype=np.float64)
        del picked, scaled, block
        say(f"     co-expression: {min(start + BLOCK, len(rows))}/{len(rows)} control cells")
    values = correlation(cross, sums, squares, len(rows), columns)
    return CoExpression(values=values.astype(np.float32), n_cells=len(rows),
                        source="control cells, log1p of depth-normalised counts")


def save(found: CoExpression, path: str | Path) -> None:
    np.savez_compressed(path, values=found.values, n_cells=np.array([found.n_cells]),
                        source=np.array([found.source]))


def load(path: str | Path) -> CoExpression:
    with np.load(path, allow_pickle=False) as data:
        return CoExpression(values=data["values"], n_cells=int(data["n_cells"][0]),
                            source=str(data["source"][0]))
