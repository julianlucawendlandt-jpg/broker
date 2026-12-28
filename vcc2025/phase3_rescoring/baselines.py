"""The mandatory in-house baselines, built and scored through this same pipeline.

Three, and none of them optional: they are the comparison the whole exercise rests on, and they
must be scored through the identical pipeline rather than quoted from a paper. A number read out
of a paper was produced by a different scorer version, on a different split, with a different
control set — differences that are invisible in a table and decisive in a conclusion.

* **Control mean.** Every perturbation is predicted to look exactly like the control cells. This
  is the "nothing happened" model, and on a metric defined relative to control it is the floor
  that a model claiming to predict perturbation effects must clear.
* **Training-perturbation mean.** Every perturbation is predicted to look like the average
  perturbation. This is the published result that mean baselines are competitive, made local to
  this pipeline so it can be compared like for like.
* **Linear additive.** Each perturbation's effect is predicted from the perturbation features by
  a ridge-penalised linear model, fitted on the training folds and applied out of fold. This is
  the strongest baseline that uses no interaction between perturbation and gene.

A prediction is written as cell-level data, because that is what the official scorer takes and
what a real submission is. The predicted profile of a perturbation is realised as cells by
*resampling the control cells* and rescaling them to the predicted mean: the result has the
count distribution of real data, the predicted pseudobulk, and no information about the truth
side, which is what a prediction must have.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy import sparse

from phase0_contract.artifacts import Profiles
from phase2_attribution import glm
from vcclib.adata import open_h5ad, read_rows, var_names
from vcclib.index import CellIndex
from vcclib.parallel import check_memory
from vcclib.seeds import SeedPath
from vcclib.sparsity import assert_sparse

#: The baselines this module builds. "control_mean" is the scorer's own reference point, so it
#: is also the natural check that the pipeline's prediction path is wired up correctly.
BASELINES = ("control_mean", "perturbation_mean", "linear_additive")


@dataclass(frozen=True)
class Prediction:
    """A predicted pseudobulk profile per perturbation, in the scorer's input units."""

    name: str
    perturbations: tuple[str, ...]
    profiles: np.ndarray
    notes: tuple[str, ...] = ()

    def profile(self, perturbation: str) -> np.ndarray:
        return self.profiles[self.perturbations.index(perturbation)]

    def as_dict(self) -> dict[str, object]:
        return {"baseline": self.name, "n_perturbations": len(self.perturbations),
                "notes": list(self.notes)}


def control_mean(profiles: Profiles, control_label: str,
                 perturbations: Sequence[str]) -> Prediction:
    """Predict the control profile for every perturbation."""
    control = profiles.mean[profiles.row(control_label)]
    return Prediction(name="control_mean", perturbations=tuple(perturbations),
                      profiles=np.tile(control, (len(perturbations), 1)),
                      notes=("every perturbation is predicted to look like the controls",))


def perturbation_mean(profiles: Profiles, perturbations: Sequence[str],
                      fold_of: Mapping[str, int] | None = None) -> Prediction:
    """Predict the mean of the *other* perturbations for each perturbation.

    Out of fold where a fold assignment is given, and leave-one-out otherwise. Either way a
    perturbation never contributes to its own prediction: a mean baseline that includes the
    perturbation it predicts has seen the answer, and on 145 perturbations that is a 1/145 leak
    — small, systematic, and in the direction that flatters the baseline.
    """
    rows = np.array([profiles.row(p) for p in perturbations], dtype=np.int64)
    matrix = profiles.mean[rows]
    out = np.empty_like(matrix)
    if fold_of:
        folds = np.array([fold_of.get(p, -1) for p in perturbations], dtype=np.int64)
        for fold in np.unique(folds):
            test = folds == fold
            train = ~test
            out[test] = (matrix[train].mean(axis=0) if train.any()
                         else matrix.mean(axis=0))
        note = "the mean of the perturbations in the other folds"
    else:
        total = matrix.sum(axis=0)
        out = (total[None, :] - matrix) / max(len(perturbations) - 1, 1)
        note = "the leave-one-out mean of the other perturbations"
    return Prediction(name="perturbation_mean", perturbations=tuple(perturbations),
                      profiles=out, notes=(note,))


def linear_additive(profiles: Profiles, control_label: str, perturbations: Sequence[str],
                     design: np.ndarray, fold_of: Mapping[str, int],
                     prior_sd: float = glm.DEFAULT_PRIOR_SD) -> Prediction:
    """Predict each perturbation's effect from its features by a ridge linear model.

    Fitted per gene on the training folds and applied out of fold, so no perturbation's own
    effect contributes to its prediction. Additive by construction: the model has no term in
    which a perturbation feature and a gene interact, which is exactly the class of model the
    `F_pair` space of Phase 2 exists to go beyond.
    """
    control = profiles.mean[profiles.row(control_label)]
    rows = np.array([profiles.row(p) for p in perturbations], dtype=np.int64)
    effects = profiles.mean[rows] - control[None, :]
    folds = np.array([fold_of.get(p, -1) for p in perturbations], dtype=np.int64)
    features = glm.design_matrix([np.asarray(design, dtype=np.float64)], len(perturbations))
    features = _standardise(features)
    predicted = np.zeros_like(effects)
    penalty = np.full(features.shape[1], 1.0 / prior_sd ** 2)
    penalty[0] = 0.0
    for fold in np.unique(folds):
        test = folds == fold
        train = (folds >= 0) & ~test
        if not test.any() or not train.any():
            continue
        x = features[train]
        coefficients = np.linalg.solve(x.T @ x + np.diag(penalty), x.T @ effects[train])
        predicted[test] = features[test] @ coefficients
        check_memory("baselines.linear_additive")
    return Prediction(name="linear_additive", perturbations=tuple(perturbations),
                      profiles=control[None, :] + predicted,
                      notes=("a ridge linear model of the effect on the perturbation features, "
                             "fitted on the training folds and applied out of fold",))


def _standardise(design: np.ndarray) -> np.ndarray:
    """Centre and scale every column but the intercept, so one ridge penalty fits them all."""
    out = np.array(design, dtype=np.float64, copy=True)
    if out.shape[1] < 2:
        return out
    body = out[:, 1:]
    centre = body.mean(axis=0, keepdims=True)
    spread = body.std(axis=0, keepdims=True)
    spread[spread == 0] = 1.0
    out[:, 1:] = (body - centre) / spread
    return out


def realise(prediction: Prediction, source: str | Path, index: CellIndex,
            cells_per_perturbation: int, sorted_source: bool,
            seed_path: SeedPath) -> tuple[sparse.csr_matrix, np.ndarray, np.ndarray]:
    """Turn predicted profiles into cell-level counts the official scorer can take.

    Control cells are resampled with replacement and each cell is rescaled, gene by gene, by the
    ratio between the predicted profile and the control profile in the scorer's own units. The
    result keeps the count distribution and library sizes of real cells while its pseudobulk is
    the prediction, which is what makes it a fair submission rather than a hint: nothing about
    the truth side enters it.

    Returns (counts, labels, gene names). The control cells themselves are carried through under
    the control label, because a submission without controls cannot be scored.
    """
    control_positions = index.positions(index.control_label)
    with open_h5ad(source) as handle:
        genes = var_names(handle)
        control_counts = read_rows(handle, index.rows_for(control_positions, sorted_source))
    control_counts = assert_sparse(control_counts, "baselines.realise")
    from vcclib.pseudobulk import mean_profile

    control_profile = mean_profile(control_counts)
    generator = seed_path.generator()
    blocks: list[sparse.csr_matrix] = [control_counts]
    labels: list[np.ndarray] = [np.full(control_counts.shape[0], index.control_label,
                                        dtype=object)]
    for name in prediction.perturbations:
        n = min(cells_per_perturbation, control_counts.shape[0])
        chosen = generator.integers(0, control_counts.shape[0], size=n)
        block = control_counts[chosen].astype(np.float64)
        ratio = _ratio(prediction.profile(name), control_profile)
        block = block @ sparse.diags(ratio)
        block.data = np.rint(block.data)
        block.eliminate_zeros()
        blocks.append(sparse.csr_matrix(block))
        labels.append(np.full(n, name, dtype=object))
        check_memory("baselines.realise")
    counts = sparse.vstack(blocks, format="csr")
    return (assert_sparse(counts, "baselines.realise"),
            np.concatenate(labels).astype(str), genes)


def _ratio(predicted: np.ndarray, control: np.ndarray) -> np.ndarray:
    """The per-gene multiplier that moves the control profile onto the predicted one.

    Both profiles are mean log1p values, so the multiplier is the ratio of the expected counts
    they imply, `expm1(predicted) / expm1(control)`. A gene the controls never express cannot be
    scaled into existence and keeps a multiplier of 1; that limitation belongs to the
    resampling construction and is recorded with the baseline.
    """
    expected_pred = np.expm1(np.maximum(np.asarray(predicted, dtype=np.float64), 0.0))
    expected_control = np.expm1(np.maximum(np.asarray(control, dtype=np.float64), 0.0))
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = np.where(expected_control > 0, expected_pred / expected_control, 1.0)
    return np.clip(np.nan_to_num(ratio, nan=1.0, posinf=1.0), 0.0, 1e3)
