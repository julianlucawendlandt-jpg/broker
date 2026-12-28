"""The data report: every fact about the dataset that a later phase is allowed to assume.

Nothing downstream may assume a fact that is not recorded here. Where an assumption in the
specification turns out to be wrong, the specification changes, not the data — so this module
*discovers* and records, and then `check_contract` states what the later phases need and says
plainly which of those requirements the file does not meet.

The report also answers the specification's open questions, because each is resolved by
inspecting the data or the scorer rather than by a decision from above.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import h5py
import numpy as np

from vcclib import scorer
from vcclib.adata import (
    MatrixSpec,
    ObsColumn,
    dataframe_columns,
    describe_obs_column,
    index_name,
    matrix_spec,
    read_obs_column,
    var_names,
)
from vcclib.errors import DataContractError

#: The `obs` columns this analysis needs to find. Each maps to the role the spec gives it.
EXPECTED_OBS = {"target_gene": "the perturbed gene", "guide_id": "guide identity per cell",
                "batch": "batch / lane"}

#: `obs` columns the spec hoped for. Their absence is a finding, not a failure: the covariates
#: are computed from the matrix instead, and the report says so.
OPTIONAL_OBS = ("total_umi", "n_genes", "n_genes_by_counts", "pct_counts_mt", "mito_fraction",
                "phase", "cell_cycle_phase", "S_score", "G2M_score")


@dataclass
class DataReport:
    """What the file contains. Written as JSON; read by every later phase."""

    path: str
    matrix: MatrixSpec
    obs_columns: list[ObsColumn]
    obs_index: str
    var_index: str
    var_columns: list[str]
    n_genes: int
    layers: dict[str, Any]
    obsm: dict[str, Any]
    other_groups: list[str]
    control_label: str
    n_control_cells: int
    perturbations: list[str]
    cells_per_perturbation: dict[str, int]
    guides_per_perturbation: dict[str, int]
    batches_per_perturbation: dict[str, int]
    targets_not_measured: list[str]
    computed_covariates: dict[str, Any] = field(default_factory=dict)
    knockdown: dict[str, float] = field(default_factory=dict)
    open_questions: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"path": self.path, "matrix": self.matrix.as_dict(),
                "obs_index": self.obs_index,
                "obs_columns": [c.as_dict() for c in self.obs_columns],
                "var_index": self.var_index, "var_columns": self.var_columns,
                "n_genes": self.n_genes, "layers": self.layers, "obsm": self.obsm,
                "other_groups": self.other_groups, "control_label": self.control_label,
                "n_control_cells": self.n_control_cells,
                "n_perturbations": len(self.perturbations),
                "perturbations": self.perturbations,
                "cells_per_perturbation": self.cells_per_perturbation,
                "guides_per_perturbation": self.guides_per_perturbation,
                "batches_per_perturbation": self.batches_per_perturbation,
                "targets_not_measured": self.targets_not_measured,
                "computed_covariates": self.computed_covariates,
                "knockdown_log2_fold_change": self.knockdown,
                "open_questions": self.open_questions, "notes": self.notes}


def discover(handle: h5py.File, path: str, control_label: str = scorer.CONTROL_PERT,
             pert_col: str = scorer.PERT_COL) -> DataReport:
    """Inspect an open h5ad and record everything the spec's discovery table asks for."""
    spec = matrix_spec(handle)
    obs_names = dataframe_columns(handle, "obs")
    columns = [describe_obs_column(handle, name) for name in obs_names]
    genes = var_names(handle)
    missing = sorted(set(EXPECTED_OBS) - set(obs_names))
    if missing:
        raise DataContractError(
            [f"obs has no column {name!r} ({EXPECTED_OBS[name]}); found: "
             f"{', '.join(obs_names)}" for name in missing])
    targets = read_obs_column(handle, pert_col)
    guides = read_obs_column(handle, "guide_id")
    batches = read_obs_column(handle, "batch")
    perturbations = sorted({str(t) for t in np.unique(targets)})
    if control_label not in perturbations:
        raise DataContractError(
            [f"no cell carries the control label {control_label!r} in obs/{pert_col}; the "
             f"distinct values begin {perturbations[:5]}"])
    report = DataReport(
        path=path, matrix=spec, obs_columns=columns, obs_index=index_name(handle, "obs"),
        var_index=index_name(handle, "var"), var_columns=dataframe_columns(handle, "var"),
        n_genes=len(genes), layers=_group_sizes(handle, "layers"),
        obsm=_group_sizes(handle, "obsm"),
        other_groups=sorted(k for k in handle if k not in ("X", "obs", "var")),
        control_label=control_label,
        n_control_cells=int(np.sum(targets == control_label)),
        perturbations=perturbations,
        cells_per_perturbation=_counts(targets),
        guides_per_perturbation=_distinct_per_group(targets, guides),
        batches_per_perturbation=_distinct_per_group(targets, batches),
        targets_not_measured=sorted(set(perturbations) - {control_label} - set(genes.tolist())))
    report.notes.extend(_structural_notes(report, obs_names))
    return report


def resolve_open_questions(report: DataReport, min_cells: int) -> dict[str, str]:
    """The spec's open questions, answered from the file and the pinned scorer."""
    counts = np.array(sorted(n for p, n in report.cells_per_perturbation.items()
                             if p != report.control_label), dtype=np.int64)
    guides = np.array([report.guides_per_perturbation[p] for p in report.perturbations
                       if p != report.control_label], dtype=np.int64)
    eligible = int(np.sum(counts >= min_cells))
    answers = {
        "scorer_normalisation":
            f"{scorer.PINNED_PACKAGE} {scorer.PINNED_VERSION} normalises each cell to the "
            "median total count and applies log1p when the input is integral, then takes the "
            "per-perturbation mean as pseudobulk and runs its own differential expression. "
            "Raw counts are therefore passed through untransformed, and the scorer applies the "
            "identical transformation to both sides of every comparison.",
        "guide_identity_retained":
            f"yes: obs/guide_id is present, with "
            f"{sum(report.guides_per_perturbation.values())} guide assignments over "
            f"{len(report.perturbations)} perturbations. "
            f"{int(np.sum(guides > 1))} of {len(guides)} perturbations carry more than one "
            "guide, so guide-stratified splitting is possible in principle but has leverage "
            "only on those; the guide variance component is reported for them and recorded as "
            "not estimable for the rest.",
        "targets_among_measured_genes":
            ("every target gene also appears as a measured gene"
             if not report.targets_not_measured else
             f"{len(report.targets_not_measured)} target genes are not measured "
             f"({', '.join(report.targets_not_measured[:10])}); their knockdown efficacy "
             "cannot be computed and they form their own category rather than taking an "
             "imputed value"),
        "minimum_cells_for_ladder":
            f"{min_cells}: {eligible} of {len(counts)} perturbations reach it. The observed "
            f"distribution is min {int(counts.min())}, median {float(np.median(counts)):.0f}, "
            f"max {int(counts.max())} cells.",
        "winning_predictions_obtainable":
            "not resolved from the data: no prediction files were published with the "
            "challenge results. Phase 3 therefore covers the organisers' reference model where "
            "its predictions can be produced, and the mandatory in-house baselines, which are "
            "computed and scored through this same pipeline.",
        "public_truths":
            "the training, validation and test matrices are all distributed with their truths, "
            "so Phases 1 and 2 run on whichever split is given and Phase 3 can be scored on a "
            "split with public truth.",
    }
    report.open_questions = answers
    return answers


def check_contract(report: DataReport, require_raw_counts: bool = True) -> list[str]:
    """What a later phase needs and the file does not provide; empty when the contract holds."""
    problems: list[str] = []
    if report.matrix.encoding != "csr_matrix":
        problems.append(f"X is {report.matrix.encoding!r}; the streaming and slicing paths "
                        "need csr_matrix")
    if require_raw_counts and not report.matrix.all_sampled_integral:
        problems.append(
            f"X is not integral over {report.matrix.sampled_nonzeros} sampled non-zeros "
            f"(min {report.matrix.sampled_min:g}, max {report.matrix.sampled_max:g}); "
            "pseudobulk and any depth subsampling need raw counts")
    if report.n_control_cells < 2:
        problems.append(f"only {report.n_control_cells} control cells; the control pool cannot "
                        "be split into two halves")
    if len(report.perturbations) < 3:
        problems.append(f"only {len(report.perturbations)} perturbations; the discrimination "
                        "metric needs others to discriminate against")
    return problems


def _structural_notes(report: DataReport, obs_names: Sequence[str]) -> list[str]:
    """The findings worth stating in prose, including what the file does *not* carry."""
    notes: list[str] = []
    absent = [name for name in OPTIONAL_OBS if name not in obs_names]
    if absent:
        notes.append(
            "obs carries none of " + ", ".join(absent) + ": total UMI, genes detected, "
            "mitochondrial fraction and cell-cycle phase are computed from the count matrix "
            "in this phase and are recorded as computed, not read.")
    if not report.layers:
        notes.append("no layers: there is one matrix and it is X.")
    if not report.obsm:
        notes.append("no obsm: there is no precomputed embedding to reuse as a feature block.")
    multi = {p: n for p, n in report.guides_per_perturbation.items()
             if n > 1 and p != report.control_label}
    notes.append(
        f"{len(multi)} of {len(report.perturbations) - 1} perturbations carry more than one "
        f"guide ({', '.join(sorted(multi)[:10])}" + ("..." if len(multi) > 10 else "") + "). "
        "Guide is part of the split stratification regardless, but the guide variance "
        "component can only be estimated where a perturbation has at least two guides.")
    if report.targets_not_measured:
        notes.append(f"{len(report.targets_not_measured)} target genes are not among the "
                     "measured genes, so their knockdown efficacy is undefined rather than "
                     "zero.")
    return notes


def _group_sizes(handle: h5py.File, key: str) -> dict[str, Any]:
    """{name: shape or nnz} of a group's members, or {} when the group is absent or empty."""
    if key not in handle:
        return {}
    out: dict[str, Any] = {}
    for name in handle[key]:
        node = handle[key][name]
        if isinstance(node, h5py.Dataset):
            out[name] = {"kind": "dense", "shape": list(node.shape), "dtype": str(node.dtype)}
        else:
            out[name] = {"kind": str(node.attrs.get("encoding-type", "group")),
                         "shape": [int(v) for v in node.attrs.get("shape", [])],
                         "nnz": int(node["data"].shape[0]) if "data" in node else None}
    return out


def _counts(values: np.ndarray) -> dict[str, int]:
    names, counts = np.unique(np.asarray(values, dtype=str), return_counts=True)
    return {str(n): int(c) for n, c in zip(names, counts, strict=True)}


def _distinct_per_group(group: np.ndarray, value: np.ndarray) -> dict[str, int]:
    """How many distinct `value`s each group holds."""
    groups = np.asarray(group, dtype=str)
    values = np.asarray(value, dtype=str)
    out: dict[str, int] = {}
    for name in np.unique(groups):
        out[str(name)] = len(np.unique(values[groups == name]))
    return out


def knockdown_efficacy(profiles: Any, control_label: str) -> dict[str, float]:
    """Each perturbation's log2 fold change of its *own* target gene against the control.

    Both a QC flag and a Phase 2 feature. It separates two failure modes that must never be
    conflated: a perturbation where the knockdown did not work, which says nothing about
    biology, and one where it worked and had no downstream consequence, which is a finding.
    A target that is not a measured gene has no value here and takes NaN, which the report
    records as its own category.
    """
    from vcclib.pseudobulk import knockdown_log2_fold_change

    gene_position = {gene: i for i, gene in enumerate(profiles.genes)}
    control_row = profiles.row(control_label)
    out: dict[str, float] = {}
    for perturbation in profiles.perturbations:
        if perturbation == control_label:
            continue
        column = gene_position.get(perturbation)
        if column is None:
            out[perturbation] = float("nan")
            continue
        out[perturbation] = knockdown_log2_fold_change(
            float(profiles.mean[profiles.row(perturbation), column]),
            float(profiles.mean[control_row, column]))
    return out


def efficacy_summary(knockdown: Mapping[str, float]) -> dict[str, Any]:
    """How many knockdowns worked, as the report states it."""
    values = np.array(list(knockdown.values()), dtype=np.float64)
    finite = values[np.isfinite(values)]
    return {"n_perturbations": len(values), "n_without_target_measured": int(len(values)
                                                                             - len(finite)),
            "n_knockdown_below_minus_0.5_log2": int(np.sum(finite < -0.5)),
            "n_knockdown_above_zero": int(np.sum(finite > 0.0)),
            "median_log2_fold_change": float(np.median(finite)) if len(finite) else float("nan")}
