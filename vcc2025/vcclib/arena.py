"""Layer 3: build a complete pseudo-submission and have the official scorer score it.

The scored object is a whole submission, not one perturbation. The discrimination metric asks
how distinguishable a perturbation is from the *other* perturbations' truths, so it has no
value for a perturbation in isolation. For every perturbation simultaneously the prediction is
the A half and the truth is the B half, and the pair goes to the scorer in one call, exactly as
a real submission would be scored.

Each side carries its own control half: the A side's controls are `A_0`, the B side's are
`B_0`. The scorer computes each side's effects against the control cells it was given, so the
two delta vectors never share control noise. Subtracting the same control mean on both sides
would correlate them and inflate the ceiling.

Counts are passed through as the file stores them — raw integer UMIs — and the scorer applies
its own normalisation to both sides identically. Nothing here transforms the data, because any
transformation applied before the scorer is a transformation a real submission would not have
had applied.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from scipy import sparse

from .adata import open_h5ad, read_rows, var_names
from .errors import DataContractError
from .index import CellIndex
from .parallel import check_memory
from .scorer import PERT_COL, Scorer, ScoreTable
from .sparsity import assert_sparse

#: A selection is {perturbation: sorted-order positions of the cells on this side}.
Selection = Mapping[str, np.ndarray]


@dataclass(frozen=True)
class SubmissionSide:
    """One side of a pseudo-submission: the counts, the per-cell labels and the gene names."""

    counts: sparse.csr_matrix
    labels: np.ndarray
    genes: np.ndarray

    @property
    def n_cells(self) -> int:
        return int(self.counts.shape[0])

    def to_anndata(self, pert_col: str = PERT_COL) -> Any:
        """The `AnnData` the scorer is handed.

        `var` is left empty but for the gene names, as the official `prep` step does, and `obs`
        carries only the perturbation column: nothing else is read, and anything else would be
        a difference from a real submission.
        """
        import anndata as ad
        import pandas as pd

        obs = pd.DataFrame({pert_col: pd.Categorical(self.labels)},
                           index=pd.RangeIndex(self.n_cells).astype(str))
        var = pd.DataFrame(index=pd.Index(self.genes, name=None))
        return ad.AnnData(X=assert_sparse(self.counts, "arena.to_anndata"), obs=obs, var=var)


def selection_size(selection: Selection) -> int:
    """How many cells a side holds; used to decide how many arena jobs may run at once."""
    return int(sum(len(v) for v in selection.values()))


def build_side(source: str | Path, index: CellIndex, selection: Selection,
               sorted_source: bool, genes: np.ndarray | None = None) -> SubmissionSide:
    """Read one side's cells from `source` and label them.

    Perturbations are read in sorted name order and their cells in position order, so the rows
    of the result are a deterministic function of the selection and two runs build the same
    matrix bit for bit.
    """
    names = sorted(selection)
    if index.control_label not in names:
        raise DataContractError(
            [f"a submission side has no control cells ({index.control_label!r}); each side "
             "must carry its own control half, or the two sides share control noise"])
    with open_h5ad(source) as handle:
        gene_names = var_names(handle) if genes is None else np.asarray(genes)
        blocks: list[sparse.csr_matrix] = []
        labels: list[np.ndarray] = []
        for name in names:
            positions = np.sort(np.asarray(selection[name], dtype=np.int64))
            if len(positions) == 0:
                continue
            rows = index.rows_for(positions, sorted_source)
            blocks.append(read_rows(handle, rows))
            labels.append(np.full(len(positions), name, dtype=object))
            check_memory("arena.build_side")
    if not blocks:
        raise DataContractError(["a submission side selected no cells at all"])
    counts = sparse.vstack(blocks, format="csr") if len(blocks) > 1 else blocks[0]
    return SubmissionSide(counts=assert_sparse(counts, "arena.build_side"),
                          labels=np.concatenate(labels).astype(str), genes=gene_names)


def score_pair(scorer: Scorer, pred: SubmissionSide, real: SubmissionSide,
               call: str, pert_col: str = PERT_COL) -> ScoreTable:
    """Score one built pair. The two sides must name the same perturbations.

    The check is made here rather than left to the scorer so the failure names the arena call
    that produced it, which is what a reader of `ceiling_raw.tsv` needs in order to act.
    """
    pred_names, real_names = set(np.unique(pred.labels)), set(np.unique(real.labels))
    if pred_names != real_names:
        only_pred = sorted(pred_names - real_names)
        only_real = sorted(real_names - pred_names)
        raise DataContractError(
            [f"{call}: the prediction side has perturbations the truth side lacks: {only_pred}"]
            * bool(only_pred)
            + [f"{call}: the truth side has perturbations the prediction lacks: {only_real}"]
            * bool(only_real))
    if not np.array_equal(pred.genes, real.genes):
        raise DataContractError([f"{call}: the two sides' gene names differ or are reordered"])
    return scorer.score(pred.to_anndata(pert_col), real.to_anndata(pert_col), call=call)


def score_selection(scorer: Scorer, source: str | Path, index: CellIndex,
                    a_selection: Selection, b_selection: Selection, sorted_source: bool,
                    call: str, pert_col: str = PERT_COL) -> ScoreTable:
    """Build both sides and score them: the whole arena step for one replicate and level."""
    with open_h5ad(source) as handle:
        genes = var_names(handle)
    pred = build_side(source, index, a_selection, sorted_source, genes)
    real = build_side(source, index, b_selection, sorted_source, genes)
    return score_pair(scorer, pred, real, call, pert_col)


def mismatched(selection: Selection, pairing: Mapping[str, str],
               control_label: str) -> dict[str, np.ndarray]:
    """A truth side relabelled so each perturbation's cells carry a *different* name.

    The Phase 1 null scores the A half of `p` against the truth of some other perturbation `q`.
    Rather than scoring one pair at a time, the whole arena is relabelled once: `pairing[p]` is
    the perturbation whose truth cells are presented under the name `p`. The control pool keeps
    its own label, because a submission without controls cannot be scored.

    `pairing` must be a bijection on the non-control perturbations, or the relabelled side
    would hold a perturbation twice and the discrimination metric would compare a truth with
    itself.
    """
    sources = [q for p, q in pairing.items() if p != control_label]
    if len(set(sources)) != len(sources):
        raise DataContractError(["the null pairing is not a bijection: a truth would appear "
                                 "under two names"])
    out: dict[str, np.ndarray] = {control_label: np.asarray(selection[control_label])}
    for name, donor in pairing.items():
        if name == control_label:
            continue
        if donor not in selection:
            raise DataContractError([f"the null pairing names {donor!r}, which the selection "
                                     "does not hold"])
        out[name] = np.asarray(selection[donor])
    return out


def draw_pairing(perturbations: Sequence[str], strata: Mapping[str, int], control_label: str,
                 generator: np.random.Generator) -> dict[str, str]:
    """A derangement within strata: each perturbation is paired with a different one like it.

    Matching on the stratum (cell-count decile x median-depth decile) is what makes the null
    informative; an unmatched null mostly measures differences in cell count. Within a stratum
    the pairing is a derangement, so no perturbation is paired with itself. A stratum with one
    member cannot be deranged and is left unpaired — the caller records that rather than
    pairing it across strata, which would reintroduce the mismatch the stratification removes.
    """
    pairing: dict[str, str] = {}
    names = [p for p in perturbations if p != control_label]
    by_stratum: dict[int, list[str]] = {}
    for name in names:
        by_stratum.setdefault(int(strata[name]), []).append(name)
    for members in by_stratum.values():
        if len(members) < 2:
            continue
        ordered = sorted(members)
        shifted = _derange(len(ordered), generator)
        for position, target in enumerate(shifted):
            pairing[ordered[position]] = ordered[target]
    return pairing


def _derange(n: int, generator: np.random.Generator, attempts: int = 100) -> np.ndarray:
    """A permutation of range(n) with no fixed point; a cyclic shift if rejection fails.

    Rejection sampling is uniform over derangements and succeeds in about e tries; the cyclic
    fallback keeps the function total for the small strata where n is 2 or 3.
    """
    if n < 2:
        raise ValueError("a derangement needs at least two elements")
    for _ in range(attempts):
        candidate = generator.permutation(n)
        if not np.any(candidate == np.arange(n)):
            return candidate
    return (np.arange(n) + 1 + generator.integers(0, n - 1)) % n
