"""Shared fixtures. Nothing here touches the real dataset or the official scorer.

The tests in this directory check the pipeline's own logic: the splits, the curve fits, the
seed paths, the table writer, the Shapley decomposition, the null machinery and the gates'
decision rules. Scoring itself is not tested here, because the one hard rule of this project is
that metric values come only from the pinned official scorer, and a test that stands in for it
would be a reimplementation of the thing we promised not to reimplement.

What the tests do instead, where a scorer is unavoidable, is substitute a `FakeScorer` whose
returned table is explicitly marked `official=False`. That flag travels into every output row,
so a number produced in a test can never be mistaken for a result.
"""
from __future__ import annotations

import numpy as np
import pytest
from scipy import sparse

from vcclib.index import Categorical, CellIndex
from vcclib.scorer import METRIC_KEYS, ScoreTable


def _categorical(name: str, labels: np.ndarray) -> Categorical:
    """A `Categorical` from raw labels, the way `CellIndex.build` makes one."""
    levels = tuple(sorted(set(labels.tolist())))
    lookup = {level: code for code, level in enumerate(levels)}
    return Categorical(name=name, levels=levels,
                       codes=np.array([lookup[v] for v in labels.tolist()], dtype=np.int64))


@pytest.fixture
def rng() -> np.random.Generator:
    return np.random.default_rng(20251218)


@pytest.fixture
def small_index() -> CellIndex:
    """Four perturbations and a control, with guides and batches that cross.

    Cells are laid out exactly as `CellIndex.build` leaves them: sorted by (target gene, guide,
    batch, original row), with the permutation mapping position back to source row.
    """
    names = ["ctrl", "A", "B", "C"]
    counts = [40, 24, 12, 7]
    labels: list[str] = []
    for name, n in zip(names, counts, strict=True):
        labels += [name] * n
    total = len(labels)
    generator = np.random.default_rng(7)
    guide = np.array([f"g{i % 2}" for i in range(total)])
    batch = np.array([f"b{i % 3}" for i in range(total)])
    offsets = np.cumsum([0, *counts])
    return CellIndex(
        perturbations=tuple(names),
        offsets=offsets.astype(np.int64),
        permutation=np.arange(total, dtype=np.int64),
        guide=_categorical("guide_id", guide),
        batch=_categorical("batch", batch),
        total_umi=generator.integers(1000, 50000, size=total).astype(np.float64),
        n_genes_detected=generator.integers(500, 5000, size=total).astype(np.float64),
        mito_fraction=generator.random(total) * 0.1,
        cell_cycle_phase=_categorical(
            "cell_cycle_phase",
            np.array(["G1", "S", "G2M"])[generator.integers(0, 3, size=total)]),
        control_label="ctrl")


@pytest.fixture
def counts_matrix() -> sparse.csr_matrix:
    """A small integer count matrix, sparse as everything in this pipeline must be."""
    generator = np.random.default_rng(11)
    dense = generator.poisson(2.0, size=(83, 25))
    dense[generator.random(dense.shape) < 0.5] = 0
    return sparse.csr_matrix(dense.astype(np.float32))


class FakeScorer:
    """A stand-in that returns a deterministic table marked as not official.

    It exists so the arena's plumbing — matching perturbation sets, identical gene order,
    relabelling for the mismatched null — can be tested without the real scorer. Its tables
    carry `official=False`, which `provenance()` writes into every row.
    """

    def __init__(self, bias: float = 0.0) -> None:
        self.bias = bias
        self.calls: list[tuple[int, int]] = []

    def score(self, pred, real) -> ScoreTable:
        self.calls.append((pred.n_cells, real.n_cells))
        perturbations = sorted(set(pred.labels.tolist()) - {"ctrl", "non-targeting"})
        values = {}
        for i, key in enumerate(METRIC_KEYS):
            generator = np.random.default_rng(abs(hash((key, len(perturbations)))) % 2**32)
            values[key] = {p: float(generator.random() + self.bias + 0.01 * i)
                           for p in perturbations}
        return ScoreTable(values=values, scorer="FakeScorer", version="test",
                          official=False, call="test")


@pytest.fixture
def fake_scorer() -> FakeScorer:
    return FakeScorer()
