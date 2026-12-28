"""Run Phase 0: the data contract and the cell index.

    python -m phase0_contract.run --input train.h5ad --out out/phase0

What it does, in order, and what each step writes:

1. inspects the h5ad and records every discovery item       -> data_report.json
2. streams the matrix for depth, quality and cycle scores   -> cells.tsv (per-cell covariates)
3. sorts the cells by (target gene, guide, batch)           -> cell_index.npz
4. streams it again for per-perturbation profiles           -> profiles.npz
5. computes each target gene's own knockdown                -> perturbations.tsv
6. states the contract the later phases rely on             -> data_report.json, manifest.json

Nothing downstream may assume a fact about the dataset that is not in `data_report.json`. The
count matrix is never held dense: both passes stream it in row blocks, and a dense copy would
be about 16 GB.

With `--write-sorted` the phase also writes a row-permuted copy of the matrix, so that every
later phase reads a perturbation's cells as one contiguous span instead of gathering scattered
rows. The copy costs as much disk as the input and is written block by block.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Sequence
from pathlib import Path

import numpy as np

from vcclib import index as cellindex
from vcclib import scorer
from vcclib.adata import BLOCK_ROWS, open_h5ad, read_obs_column, var_names, write_sorted
from vcclib.errors import DataContractError, VccError
from vcclib.manifest import Manifest
from vcclib.seeds import SeedPath
from vcclib.tables import write_table

from . import artifacts, covariates, discover

#: The minimum cell count a perturbation needs to enter the Phase 1 ladder. Proposed by the
#: spec as 100 and confirmed here against the observed distribution rather than adopted blind;
#: the data report states how many perturbations reach it.
DEFAULT_MIN_CELLS = 100

#: Per-cell covariate table.
CELL_COLUMNS = ("cell", "target_gene", "guide_id", "batch", "total_umi", "n_genes_detected",
                "mito_fraction", "s_score", "g2m_score", "cell_cycle_phase", "sorted_position")

#: Per-perturbation table: the facts Phase 1 strata and Phase 2 features are built from.
PERTURBATION_COLUMNS = ("target_gene", "n_cells", "n_guides", "n_batches", "median_total_umi",
                        "mean_total_umi", "median_genes_detected", "median_mito_fraction",
                        "target_measured", "knockdown_log2_fold_change", "basal_expression",
                        "effect_l2", "n_cells_ge_min")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="phase0_contract", description=__doc__,
                                    formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", type=Path, required=True, help="the training h5ad")
    parser.add_argument("--out", type=Path, required=True, help="output directory")
    parser.add_argument("--pert-col", default=scorer.PERT_COL)
    parser.add_argument("--control-pert", default=scorer.CONTROL_PERT)
    parser.add_argument("--min-cells", type=int, default=DEFAULT_MIN_CELLS)
    parser.add_argument("--block-rows", type=int, default=BLOCK_ROWS)
    parser.add_argument("--root-seed", type=int, default=20251218)
    parser.add_argument("--write-sorted", action="store_true",
                        help="also write a row-permuted copy of the matrix (same size as the "
                             "input); later phases then read contiguous spans")
    parser.add_argument("--no-checksum", action="store_true",
                        help="skip the input checksum (it reads the whole file once)")
    parser.add_argument("--quiet", action="store_true")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    started = time.time()

    def say(text: str) -> None:
        if not args.quiet:
            print(text, flush=True)

    record = Manifest.start("phase0", args.root_seed, {
        "input": args.input, "out": args.out, "pert_col": args.pert_col,
        "control_pert": args.control_pert, "min_cells": args.min_cells,
        "block_rows": args.block_rows, "write_sorted": args.write_sorted,
        "scorer_pin": f"{scorer.PINNED_PACKAGE}=={scorer.PINNED_VERSION}"})
    record.note(f"installed scorer: {scorer.installed_version() or 'absent'}")

    say("1/6  inspecting the file ...")
    with record.timed("discover"), open_h5ad(args.input) as handle:
        report = discover.discover(handle, str(args.input), args.control_pert, args.pert_col)
        genes = var_names(handle)
        targets = read_obs_column(handle, args.pert_col)
        guides = read_obs_column(handle, "guide_id")
        batches = read_obs_column(handle, "batch")
    say(f"     {report.matrix.shape[0]} cells x {report.n_genes} genes, "
        f"{report.matrix.nnz} non-zeros, {len(report.perturbations)} perturbations "
        f"({report.n_control_cells} control cells)")

    say("2/6  streaming the matrix for depth and quality ...")
    with record.timed("scan_cells"):
        scan = covariates.scan_cells(args.input, genes, block_rows=args.block_rows)
    say(f"     median {scan.median_total:.0f} UMI per cell, "
        f"median {np.median(scan.n_genes_detected):.0f} genes detected")

    say("3/6  streaming it again for profiles and cell-cycle scores ...")
    with record.timed("profiles"):
        profiles, cycle = covariates.accumulate_profiles(
            args.input, targets, genes, scan.median_total, scan.gene_total,
            SeedPath.root(args.root_seed).then(phase="phase0", step="cell_cycle"),
            block_rows=args.block_rows)
        profiles.save(out / "profiles.npz")
    phases = cycle.phase()
    say(f"     phases {artifacts.value_counts(phases)}")

    say("4/6  sorting the cells by (target gene, guide, batch) ...")
    with record.timed("build_index"):
        index = cellindex.build(
            target_gene=targets, guide_id=guides, batch=batches, total_umi=scan.total_umi,
            n_genes_detected=scan.n_genes_detected, mito_fraction=scan.mito_fraction,
            control_label=args.control_pert, cell_cycle_phase=phases)
        index.save(out / "cell_index.npz")

    say("5/6  knockdown efficacy of each target gene ...")
    with record.timed("knockdown"):
        knockdown = discover.knockdown_efficacy(profiles, args.control_pert)
        report.knockdown = knockdown
    summary = discover.efficacy_summary(knockdown)
    say(f"     {summary}")

    sorted_copy: Path | None = None
    if args.write_sorted:
        say("5b   writing the row-permuted copy of the matrix ...")
        with record.timed("write_sorted"):
            sorted_copy = write_sorted(args.input, out / "sorted.h5ad", index.permutation,
                                       block_rows=args.block_rows)

    say("6/6  writing the report and the tables ...")
    report.computed_covariates = {
        "source": "computed from X in this phase; obs carries none of them",
        "normalisation_target_sum": scan.median_total,
        "cell_cycle": {"method": "mean normalised log1p expression of the Tirosh S and G2M "
                                 "marker sets, each minus an expression-matched control set "
                                 "drawn from the same expression bins (scanpy's rule)",
                        "threshold": artifacts.CYCLING_THRESHOLD,
                        "bins": covariates.CYCLE_BINS,
                        "control_per_marker": covariates.CYCLE_CONTROL_SIZE,
                        **cycle.summary()},
        **scan.summary()}
    discover.resolve_open_questions(report, args.min_cells)
    problems = discover.check_contract(report)
    for problem in problems:
        report.notes.append(f"CONTRACT: {problem}")
        record.note(f"contract problem: {problem}")

    written = [
        write_table(out / "cells.tsv", CELL_COLUMNS,
                    _cell_rows(index, scan, cycle, targets, guides, batches, phases),
                    sort_by=("cell",)),
        write_table(out / "perturbations.tsv", PERTURBATION_COLUMNS,
                    _perturbation_rows(index, profiles, report, args),
                    sort_by=("target_gene",)),
    ]
    (out / "data_report.json").write_text(
        json.dumps(report.as_dict(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8")
    record.add_input("training_h5ad", args.input, checksum=not args.no_checksum)
    for path in [*written, out / "data_report.json", out / "cell_index.npz",
                 out / "profiles.npz"]:
        record.add_output(path.name, path)
    if sorted_copy is not None:
        record.outputs["sorted.h5ad"] = {"path": str(sorted_copy),
                                        "bytes": sorted_copy.stat().st_size, "sha256": None}
        record.note("sorted.h5ad is not checksummed: it is a 15 GB derived file and its "
                    "provenance is the input checksum plus the permutation in cell_index.npz")
    record.write(out / "manifest.json")
    say(f"     {len(written) + 3} files in {out}")
    say(f"done in {time.time() - started:.0f} s")
    if problems:
        say("\nThe data contract is NOT met. Later phases will refuse to run:")
        for problem in problems:
            say(f"  - {problem}")
        return 1
    return 0


def _cell_rows(index: cellindex.CellIndex, scan: covariates.CellScan,
               cycle: covariates.CycleScores, targets: np.ndarray, guides: np.ndarray,
               batches: np.ndarray, phases: np.ndarray) -> list[dict]:
    """One row per cell, in file order, carrying its position in the sorted order."""
    position_of = np.empty(index.n_cells, dtype=np.int64)
    position_of[index.permutation] = np.arange(index.n_cells)
    return [{"cell": int(i), "target_gene": str(targets[i]), "guide_id": str(guides[i]),
             "batch": str(batches[i]), "total_umi": float(scan.total_umi[i]),
             "n_genes_detected": int(scan.n_genes_detected[i]),
             "mito_fraction": float(scan.mito_fraction[i]),
             "s_score": float(cycle.s_score[i]), "g2m_score": float(cycle.g2m_score[i]),
             "cell_cycle_phase": str(phases[i]),
             "sorted_position": int(position_of[i])} for i in range(index.n_cells)]


def _perturbation_rows(index: cellindex.CellIndex, profiles: covariates.Profiles,
                       report: discover.DataReport, args: argparse.Namespace) -> list[dict]:
    """One row per perturbation: what Phase 1's strata and Phase 2's Level A are built from."""
    from vcclib.pseudobulk import delta, effect_magnitude

    gene_position = {gene: i for i, gene in enumerate(profiles.genes)}
    control_profile = profiles.profile(args.control_pert)
    rows = []
    for name in index.perturbations:
        positions = index.positions(name)
        column = gene_position.get(name)
        effect = delta(profiles.profile(name), control_profile)
        rows.append({
            "target_gene": name, "n_cells": len(positions),
            "n_guides": index.guide_count(name), "n_batches": index.batch_count(name),
            "median_total_umi": float(np.median(index.total_umi[positions])),
            "mean_total_umi": float(np.mean(index.total_umi[positions])),
            "median_genes_detected": float(np.median(index.n_genes_detected[positions])),
            "median_mito_fraction": float(np.median(index.mito_fraction[positions])),
            "target_measured": column is not None,
            "knockdown_log2_fold_change": report.knockdown.get(name, float("nan")),
            "basal_expression": (float(control_profile[column]) if column is not None
                                 else float("nan")),
            "effect_l2": effect_magnitude(effect),
            "n_cells_ge_min": bool(len(positions) >= args.min_cells)})
    return rows


if __name__ == "__main__":
    try:
        sys.exit(main())
    except DataContractError as error:
        print("The data does not meet the contract:", file=sys.stderr)
        for problem in error.problems:
            print(f"  - {problem}", file=sys.stderr)
        sys.exit(2)
    except VccError as error:
        print(f"error: {error}", file=sys.stderr)
        sys.exit(2)
