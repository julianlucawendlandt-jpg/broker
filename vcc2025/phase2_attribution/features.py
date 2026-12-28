"""The three feature spaces, and the mechanism blocks they are grouped into.

    F_pert   perturbations x k1   properties of the knocked-down gene
    F_gene   genes x k2           properties of each readout gene
    F_pair   perturbations x genes x k3   properties of the relationship between the two

`F_pert` is the only space that can generalise to an unseen perturbation. `F_gene` determines
detectability and is identical across perturbations. `F_pair` is where perturbation-specific
biology lives, and it is held sparse and materialised one block at a time: dense, it is 145 x
18 080 x k floats, which neither fits nor is needed.

Cell-level variables — depth, cycle phase, batch — are **covariates to control**, not
predictors, and appear here only as the technical block whose job is to be controlled for. The
2025 data has one cell line, so cell-type features have no variance and cannot carry signal;
`blocks.analyse` drops any feature with no variance and records the drop.

**On annotations that are not in the data.** The specification's candidate list includes blocks
that require external resources: transcription-factor status, protein-complex membership,
regulatory out-degree, paralogy, pluripotency-network membership, stem-cell essentiality,
transcript half-life, known regulatory edges, pathway distance, and a learned embedding of the
target gene. None of those is derivable from the count matrix, and none is fabricated here. Each
is declared as a block that this module can *load* from a user-supplied annotation table, and
which is reported as not supplied when no table is given. An absent block is a stated gap in the
feature set; an invented one would be a fabricated finding.

The spec's own warning about provenance applies to whatever is supplied: essentiality and most
functional annotation derive from cancer cell lines, while this dataset is H1 embryonic stem
cells. That mismatch is a known weakness of the feature set and a candidate explanation if a
functional block underperforms, and it is recorded with the block rather than left implicit.
"""
from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from phase0_contract.artifacts import Profiles

#: The mechanism blocks of the perturbation space that this module builds from the data alone.
DATA_PERT_BLOCKS = ("technical", "target_basal_state", "knockdown")

#: The mechanism blocks of the gene space built from the data alone.
DATA_GENE_BLOCKS = ("readout_properties",)

#: The mechanism blocks of the pair space built from the data alone.
DATA_PAIR_BLOCKS = ("relationship",)

#: Blocks that need an external annotation table, with what each would need and the provenance
#: caveat that applies to it. Reported as not supplied when no table provides them.
ANNOTATION_BLOCKS: Mapping[str, Mapping[str, str]] = {
    "target_function": {
        "space": "pert",
        "needs": "transcription-factor status, protein-complex membership, regulatory "
                 "out-degree, paralog presence",
        "provenance": "most functional annotation derives from cancer cell lines, not H1 "
                      "embryonic stem cells; treat a mismatch as a known weakness of the "
                      "feature set and as a candidate explanation if this block underperforms"},
    "cell_context_fit": {
        "space": "pert",
        "needs": "pluripotency-network membership, stem-cell essentiality",
        "provenance": "essentiality is usually measured in cancer lines; an H1-specific screen "
                      "is the annotation this block actually wants"},
    "learned": {
        "space": "pert",
        "needs": "a model embedding of the target gene, as a block to compare against the "
                 "hand-built ones",
        "provenance": "an embedding trained on expression data may encode basal expression, "
                      "which the stratified null is what distinguishes"},
    "readout_annotation": {
        "space": "gene",
        "needs": "transcript half-life",
        "provenance": "half-life measurements are cell-line specific"},
    "pair_annotation": {
        "space": "pair",
        "needs": "shared complex, known regulatory edge, pathway distance",
        "provenance": "regulatory networks are largely assembled from other cell types"},
}


@dataclass(frozen=True)
class Space:
    """One feature space: the row names, the feature names, the values, and their blocks."""

    name: str
    rows: tuple[str, ...]
    features: tuple[str, ...]
    values: np.ndarray
    block_of: Mapping[str, str]
    notes: tuple[str, ...] = field(default=())

    def column(self, feature: str) -> np.ndarray:
        return self.values[:, self.features.index(feature)]

    def block_columns(self, block: str) -> np.ndarray:
        """The column indices belonging to one block."""
        return np.array([i for i, f in enumerate(self.features)
                         if self.block_of.get(f) == block], dtype=np.int64)

    def blocks(self) -> tuple[str, ...]:
        return tuple(sorted({self.block_of[f] for f in self.features if f in self.block_of}))

    def as_dict(self) -> dict[str, object]:
        return {"space": self.name, "n_rows": len(self.rows),
                "n_features": len(self.features), "features": list(self.features),
                "blocks": {b: [f for f in self.features if self.block_of.get(f) == b]
                           for b in self.blocks()},
                "notes": list(self.notes)}


def perturbation_space(rows: Sequence[Mapping[str, str]],
                       annotations: Mapping[str, Mapping[str, float]] | None = None,
                       annotation_blocks: Mapping[str, str] | None = None) -> Space:
    """`F_pert` from Phase 0's `perturbations.tsv`, plus any supplied annotations.

    Three blocks come from the data: `technical` (what the experiment did), `target_basal_state`
    (what the gene was doing before it was touched) and `knockdown` (whether the reagent
    worked). The separation of the last two from the first is what lets the attribution
    distinguish biology from bookkeeping.
    """
    from vcclib.tables import parse_float

    names = [r["target_gene"] for r in rows]
    built: dict[str, list[float]] = {}
    block_of: dict[str, str] = {}

    def add(feature: str, block: str, values: Sequence[float]) -> None:
        built[feature] = [float(v) for v in values]
        block_of[feature] = block

    add("n_cells", "technical", [parse_float(r["n_cells"]) for r in rows])
    add("log_n_cells", "technical", [math.log(max(parse_float(r["n_cells"]), 1.0))
                                     for r in rows])
    add("n_guides", "technical", [parse_float(r["n_guides"]) for r in rows])
    add("n_batches", "technical", [parse_float(r["n_batches"]) for r in rows])
    add("median_total_umi", "technical", [parse_float(r["median_total_umi"]) for r in rows])
    add("median_genes_detected", "technical",
        [parse_float(r["median_genes_detected"]) for r in rows])
    add("median_mito_fraction", "technical",
        [parse_float(r["median_mito_fraction"]) for r in rows])
    add("basal_expression", "target_basal_state",
        [parse_float(r["basal_expression"]) for r in rows])
    add("knockdown_log2_fold_change", "knockdown",
        [parse_float(r["knockdown_log2_fold_change"]) for r in rows])
    notes: list[str] = []
    if annotations:
        for feature in sorted({k for values in annotations.values() for k in values}):
            add(feature, (annotation_blocks or {}).get(feature, "target_function"),
                [annotations.get(name, {}).get(feature, math.nan) for name in names])
    else:
        notes.append("no annotation table supplied: the blocks "
                     + ", ".join(k for k, v in sorted(ANNOTATION_BLOCKS.items())
                                 if v["space"] == "pert")
                     + " are absent from the feature set, which is a stated gap and not a "
                       "finding of no effect")
    features = tuple(built)
    return Space(name="F_pert", rows=tuple(names), features=features,
                 values=np.column_stack([built[f] for f in features]) if features
                 else np.zeros((len(names), 0)),
                 block_of=block_of, notes=tuple(notes))


def gene_space(profiles: Profiles, control_label: str,
               annotations: Mapping[str, Mapping[str, float]] | None = None) -> Space:
    """`F_gene`: what each readout gene is like, before any perturbation touches it.

    Built from the control cells' profile, so it describes detectability rather than response.
    Identical across perturbations by construction, which is what makes it a separate space: it
    cannot explain why one perturbation differs from another, only why one gene is easier to
    measure than another.
    """
    control = profiles.row(control_label)
    built = {
        "basal_expression": profiles.mean[control],
        "basal_dispersion": profiles.variance[control],
        "detection_rate": profiles.detection[control],
        "log_basal_expression": np.log1p(np.maximum(profiles.mean[control], 0.0)),
    }
    block_of = dict.fromkeys(built, "readout_properties")
    notes: list[str] = []
    if annotations:
        for feature in sorted({k for values in annotations.values() for k in values}):
            built[feature] = np.array([annotations.get(g, {}).get(feature, math.nan)
                                       for g in profiles.genes], dtype=np.float64)
            block_of[feature] = "readout_annotation"
    else:
        notes.append("no gene annotation supplied: transcript half-life and anything else in "
                     "the readout_annotation block is absent from the feature set")
    features = tuple(built)
    return Space(name="F_gene", rows=tuple(profiles.genes), features=features,
                 values=np.column_stack([built[f] for f in features]), block_of=block_of,
                 notes=tuple(notes))


def pair_block(profiles: Profiles, control_label: str, perturbations: Sequence[str],
               pert_rows: Sequence[int],
               gene_rows: Sequence[int]) -> tuple[np.ndarray, tuple[str, ...],
                                                  dict[str, str]]:
    """The `relationship` block of `F_pair`, materialised for the given rows only.

    `pert_rows` and `gene_rows` are parallel: one entry each per (perturbation, gene) row the
    caller wants, `pert_rows` indexing into `perturbations` and `gene_rows` into the gene axis.
    Materialised on demand, one block at a time, because a dense `F_pair` over every pair is
    145 x 18 080 x k and neither fits nor is needed: the attribution reads it fold by fold.

    Three features, and what each is *not* is as important as what it is:

    * `coexpression_with_target` — how the readout gene's profile moves with the target gene's
      across the other perturbations. Computed **leave-one-out**: perturbation p's own row is
      excluded from its own correlation. Including it would let the feature encode a piece of
      the very delta the model is asked to predict, and the attribution would reward a block
      for containing the answer.
    * `is_target_gene` — whether the readout gene *is* the gene being knocked down. A strong and
      entirely legitimate pair feature; the on-target effect is the most predictable thing in
      the dataset, and a model that cannot get it is not predicting anything.
    * `basal_expression_gap` — the distance between the two genes' basal expression ranks, as a
      share of the gene axis. Relational and derived only from the control cells.

    There is deliberately **no feature equal to the observed delta**. An earlier draft of this
    module carried the pair's measured effect as a "feature", which is the Level B outcome under
    another name: it would have taken nearly the whole attribution and meant nothing at all.
    """
    pert_rows = np.asarray(pert_rows, dtype=np.int64)
    gene_rows = np.asarray(gene_rows, dtype=np.int64)
    if len(pert_rows) != len(gene_rows):
        raise ValueError(f"pair_block needs one perturbation per gene row: got "
                         f"{len(pert_rows)} and {len(gene_rows)}")
    names = [str(p) for p in perturbations]
    position = {gene: i for i, gene in enumerate(profiles.genes)}
    target_column = np.array([position.get(n, -1) for n in names], dtype=np.int64)
    matrix, keep_of = _effect_matrix(profiles, control_label, names)
    control = profiles.mean[profiles.row(control_label)]
    order = np.argsort(np.argsort(control)) / max(len(control) - 1, 1)

    coexpression = np.full(len(pert_rows), math.nan)
    for p in np.unique(pert_rows):
        target = int(target_column[p])
        if target < 0:
            continue
        rows = pert_rows == p
        coexpression[rows] = _leave_one_out_correlation(
            matrix, target, gene_rows[rows], keep_of.get(names[int(p)], -1))

    values = np.column_stack([
        coexpression,
        (gene_rows == target_column[pert_rows]).astype(np.float64),
        np.abs(order[gene_rows] - np.where(target_column[pert_rows] >= 0,
                                           order[np.maximum(target_column[pert_rows], 0)],
                                           math.nan)),
    ])
    features = ("coexpression_with_target", "is_target_gene", "basal_expression_gap")
    return values, features, dict.fromkeys(features, "relationship")


def _effect_matrix(profiles: Profiles, control_label: str,
                   names: Sequence[str]) -> tuple[np.ndarray, dict[str, int]]:
    """The per-perturbation effect profiles the co-expression is measured over.

    Rows are the perturbations in `names` that the profiles actually hold, the control excluded,
    and the returned map says which row each name occupies so a leave-one-out can drop it.
    """
    present = [n for n in names if n in profiles.perturbations and n != control_label]
    rows = np.array([profiles.row(n) for n in present], dtype=np.int64)
    control = profiles.mean[profiles.row(control_label)]
    return profiles.mean[rows] - control[None, :], {n: i for i, n in enumerate(present)}


def _leave_one_out_correlation(matrix: np.ndarray, target: int, genes: np.ndarray,
                               drop: int) -> np.ndarray:
    """Correlation of each gene's column with `target`'s, over all rows except `drop`.

    Computed from the full column sums with the dropped row's contribution subtracted, so the
    cost is one pass over the sampled columns rather than one correlation matrix per
    perturbation. Exact, not an approximation of the leave-one-out value.
    """
    n = matrix.shape[0] - (1 if 0 <= drop < matrix.shape[0] else 0)
    if n < 3 or len(genes) == 0:
        return np.full(len(genes), math.nan)
    x = matrix[:, target]
    y = matrix[:, genes]
    sum_x, sum_xx = x.sum(), (x * x).sum()
    sum_y, sum_yy = y.sum(axis=0), (y * y).sum(axis=0)
    sum_xy = y.T @ x
    if 0 <= drop < matrix.shape[0]:
        dx, dy = x[drop], y[drop]
        sum_x, sum_xx = sum_x - dx, sum_xx - dx * dx
        sum_y, sum_yy = sum_y - dy, sum_yy - dy * dy
        sum_xy = sum_xy - dx * dy
    covariance = n * sum_xy - sum_x * sum_y
    spread = np.sqrt(np.maximum(n * sum_xx - sum_x ** 2, 0.0)
                     * np.maximum(n * sum_yy - sum_y ** 2, 0.0))
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(spread > 0, covariance / spread, math.nan)


def load_annotations(path: str | Path) -> tuple[dict[str, dict[str, float]],
                                                dict[str, str], list[str]]:
    """Read a user-supplied annotation table: (values by row, block of each feature, notes).

    The table is a TSV whose first column names the gene and whose remaining columns are
    numeric features. A sidecar JSON of the same stem may declare which mechanism block each
    feature belongs to; a feature with no declaration is reported, not guessed at, because
    grouping by source database rather than by mechanism is the failure the spec names.
    """
    from vcclib.tables import parse_float, read_table

    path = Path(path)
    rows = read_table(path)
    if not rows:
        return {}, {}, [f"{path} holds no rows"]
    key = next(iter(rows[0]))
    features = [c for c in rows[0] if c != key]
    values = {row[key]: {c: parse_float(row[c]) for c in features} for row in rows}
    sidecar = path.with_suffix(".blocks.json")
    declared: dict[str, str] = {}
    notes: list[str] = []
    if sidecar.exists():
        declared = {str(k): str(v) for k, v in
                    json.loads(sidecar.read_text(encoding="utf-8")).items()}
    undeclared = [f for f in features if f not in declared]
    if undeclared:
        notes.append(f"{len(undeclared)} annotation features have no declared mechanism block "
                     f"and are grouped under 'target_function' by default: "
                     f"{', '.join(sorted(undeclared)[:10])}. Declare them in "
                     f"{sidecar.name} to group by mechanism rather than by source.")
    return values, declared, notes


def missing_blocks(supplied: Mapping[str, str]) -> dict[str, dict[str, str]]:
    """The annotation blocks no supplied table provides, with what each would have needed."""
    provided = set(supplied.values())
    return {name: dict(detail) for name, detail in sorted(ANNOTATION_BLOCKS.items())
            if name not in provided}
