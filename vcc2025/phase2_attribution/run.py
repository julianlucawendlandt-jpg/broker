"""Run Phase 2: which classes of information carry signal, and which only appear to.

    python -m phase2_attribution.run --phase0 out/phase0 --phase1 out/phase1 \
        --out out/phase2 --de-table out/phase2/de_table.tsv

What it does, in order, and what each step writes:

1. builds the three feature spaces                        -> features.json
2. runs the identifiability pre-check on each             -> identifiability.tsv, .json
3. freezes the folds, grouped and cluster-aware           -> folds.json
4. decomposes held-out log likelihood over blocks         -> attribution.tsv
5. tests each block against its stratified null           -> block_nulls.tsv
6. reports what was and was not attributable              -> manifest.json

Two response levels, as the spec sets them:

* **Level A, per perturbation.** Outcomes: the ceiling from Phase 1, the effect magnitude, and
  the number of differentially expressed genes. A few hundred rows; only `F_pert` applies.
* **Level B, per (perturbation, gene).** Outcomes: the signed effect and a DE indicator.
  Millions of rows; all three spaces apply.

Level B has millions of rows, but the effective sample size for generalising to a new
perturbation is still the number of *perturbations*, because rows sharing a perturbation are
strongly dependent. Hence two rules that are not optional and are enforced here: every interval
is a cluster bootstrap over perturbations, and every fold is grouped by perturbation. Row-level
standard errors would be wrong by orders of magnitude and would make every feature look
significant.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

import numpy as np

from phase0_contract.artifacts import Profiles
from vcclib.errors import VccError
from vcclib.index import CellIndex
from vcclib.manifest import Manifest
from vcclib.seeds import SeedPath
from vcclib.stats import cluster_bootstrap_ci
from vcclib.tables import parse_float, read_table, write_table

from . import blocks, features, folds, glm, nulls, shapley

#: Columns of `attribution.tsv`.
ATTRIBUTION_COLUMNS = ("level", "outcome", "space", "block", "delta_ll", "monte_carlo_se",
                       "share", "ci_lo", "ci_hi", "method", "family", "n_rows",
                       "n_perturbations", "total_improvement", "seed_path")

#: Columns of `block_nulls.tsv`.
NULL_COLUMNS = ("level", "outcome", "block", "observed_delta_ll", "null_median", "null_p95",
                "p_value", "n_permutations", "stratum_leverage", "carries_signal",
                "seed_path")

#: Columns of `identifiability.tsv`.
IDENTIFIABILITY_COLUMNS = ("space", "feature", "block", "dropped", "max_abs_correlation",
                           "d_eff", "condition_number")

#: Level A outcomes and the likelihood each is fitted with.
LEVEL_A_OUTCOMES = {"ceiling": "gaussian", "effect_l2": "gaussian", "n_de_genes": "gaussian"}

#: Level B outcomes.
LEVEL_B_OUTCOMES = {"signed_effect": "gaussian", "is_de": "bernoulli"}


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="phase2_attribution", description=__doc__,
                                    formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--phase0", type=Path, required=True)
    parser.add_argument("--phase1", type=Path, default=None,
                        help="Phase 1's output; without it the ceiling outcome is skipped")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--de-table", type=Path, default=None,
                        help="the official DE table from `phase2_attribution.de`; without it "
                             "the DE outcomes are skipped rather than computed another way")
    parser.add_argument("--annotations", type=Path, default=None,
                        help="a user-supplied per-gene annotation table; absent blocks are "
                             "reported as gaps, never invented")
    parser.add_argument("--metric", default="discrimination_score_l1",
                        help="which metric's ceiling is the Level A outcome")
    parser.add_argument("--n-folds", type=int, default=folds.DEFAULT_N_FOLDS)
    parser.add_argument("--permutations", type=int, default=nulls.DEFAULT_PERMUTATIONS)
    parser.add_argument("--shapley-permutations", type=int,
                        default=shapley.DEFAULT_PERMUTATIONS)
    parser.add_argument("--bootstrap", type=int, default=1000)
    parser.add_argument("--level-b-genes", type=int, default=2000,
                        help="genes sampled for Level B; the full 18 080 x 145 is 2.6 M rows "
                             "and every block null refits it 1000 times")
    parser.add_argument("--root-seed", type=int, default=20251218)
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

    index = CellIndex.load(Path(args.phase0) / "cell_index.npz")
    profiles = Profiles.load(Path(args.phase0) / "profiles.npz")
    perturbation_rows = [r for r in read_table(Path(args.phase0) / "perturbations.tsv")
                         if r["target_gene"] != index.control_label]
    record = Manifest.start("phase2", args.root_seed, {
        "phase0": args.phase0, "phase1": args.phase1, "de_table": args.de_table,
        "annotations": args.annotations, "metric": args.metric, "n_folds": args.n_folds,
        "permutations": args.permutations,
        "shapley_permutations": args.shapley_permutations, "bootstrap": args.bootstrap,
        "level_b_genes": args.level_b_genes})

    say("1/6  building the feature spaces ...")
    annotations, declared, notes = ({}, {}, [])
    if args.annotations:
        annotations, declared, notes = features.load_annotations(args.annotations)
    for note in notes:
        record.note(note)
    pert_space = features.perturbation_space(perturbation_rows, annotations, declared)
    gene_space = features.gene_space(profiles, index.control_label)
    for note in (*pert_space.notes, *gene_space.notes):
        record.note(note)
    gaps = features.missing_blocks(declared)
    record.parameters["missing_annotation_blocks"] = gaps
    say(f"     F_pert {len(pert_space.features)} features in {len(pert_space.blocks())} "
        f"blocks; F_gene {len(gene_space.features)} in {len(gene_space.blocks())}; "
        f"{len(gaps)} annotation blocks not supplied")

    say("2/6  identifiability pre-check ...")
    checks = {}
    for space in (pert_space, gene_space):
        prior = {f: space.block_of[f] for f in space.features if f in space.block_of}
        checks[space.name] = blocks.analyse(space.name, space.features, space.values,
                                            prior_blocks=prior)
        check = checks[space.name]
        standing = ("interpretable" if check.coefficients_interpretable
                    else "NOT interpretable — block-level results only")
        say(f"     {space.name}: d_eff {check.d_eff:.2f}, condition number "
            f"{check.condition_number:.3g}, {len(check.blocks)} blocks, "
            f"coefficients {standing}")
    write_table(out / "identifiability.tsv", IDENTIFIABILITY_COLUMNS,
                [row for c in checks.values() for row in c.rows()],
                sort_by=("space", "feature"))
    (out / "identifiability.json").write_text(
        json.dumps({k: v.as_dict() for k, v in checks.items()}, indent=2, sort_keys=True)
        + "\n", encoding="utf-8")

    say("3/6  freezing the folds ...")
    names = list(pert_space.rows)
    effects = np.vstack([profiles.mean[profiles.row(n)]
                         - profiles.mean[profiles.row(index.control_label)] for n in names])
    clusters = folds.coexpression_clusters(names, effects)
    assignment = folds.load_or_freeze(
        out / "folds.json",
        folds.build(names, dict.fromkeys(names, 1.0), clusters, args.n_folds,
                    balanced_on="perturbations per fold"))
    say(f"     {assignment.n_folds} folds over {len(names)} perturbations in "
        f"{len(set(clusters.values()))} clusters")
    record.parameters["folds"] = assignment.as_dict()

    de_rows = read_table(args.de_table) if args.de_table and Path(args.de_table).exists() else []
    if not de_rows:
        record.note("no official DE table supplied: the DE outcomes (Level A n_de_genes and "
                    "Level B is_de) are skipped. They are not computed another way, because an "
                    "indicator from a second opinion about DE would attribute signal to "
                    "features that predict this analysis's notion of DE rather than the one "
                    "the challenge metric scores.")

    say("4/6  Level A attribution ...")
    attribution_rows: list[dict] = []
    null_rows: list[dict] = []
    with record.timed("level_a"):
        a_rows, a_nulls = _level_a(args, pert_space, checks, assignment,
                                   perturbation_rows, de_rows, record, say)
        attribution_rows += a_rows
        null_rows += a_nulls

    say("5/6  Level B attribution ...")
    with record.timed("level_b"):
        b_rows, b_nulls = _level_b(args, index, profiles, pert_space, gene_space, assignment,
                                   de_rows, record, say)
        attribution_rows += b_rows
        null_rows += b_nulls

    say("6/6  writing ...")
    written = [write_table(out / "attribution.tsv", ATTRIBUTION_COLUMNS, attribution_rows,
                           sort_by=("level", "outcome", "block")),
               write_table(out / "block_nulls.tsv", NULL_COLUMNS, null_rows,
                           sort_by=("level", "outcome", "block"))]
    (out / "features.json").write_text(
        json.dumps({"F_pert": pert_space.as_dict(), "F_gene": gene_space.as_dict(),
                    "missing_annotation_blocks": gaps}, indent=2, sort_keys=True) + "\n",
        encoding="utf-8")
    for path in [*written, out / "identifiability.tsv", out / "features.json"]:
        record.add_output(path.name, path)
    record.write(out / "manifest.json")
    say(f"done in {time.time() - started:.0f} s")
    return 0


def _outcome_vector(name: str, perturbation_rows: Sequence[Mapping[str, str]],
                    phase1: Path | None, metric: str,
                    de_rows: Sequence[Mapping[str, str]]) -> np.ndarray | None:
    """One Level A outcome, aligned to `perturbation_rows`, or None if unavailable."""
    names = [r["target_gene"] for r in perturbation_rows]
    if name == "effect_l2":
        return np.array([parse_float(r["effect_l2"]) for r in perturbation_rows])
    if name == "ceiling":
        if phase1 is None or not (Path(phase1) / "ceiling_summary.tsv").exists():
            return None
        table = {r["target_gene"]: parse_float(r["ceiling"])
                 for r in read_table(Path(phase1) / "ceiling_summary.tsv")
                 if r["metric"] == metric}
        return np.array([table.get(n, math.nan) for n in names])
    if name == "n_de_genes":
        if not de_rows:
            return None
        counts: dict[str, int] = {}
        for row in de_rows:
            if row["is_de"] == "true":
                counts[row["target_gene"]] = counts.get(row["target_gene"], 0) + 1
        return np.array([float(counts.get(n, 0)) for n in names])
    return None


def _level_a(args: argparse.Namespace, space: features.Space,
             checks: Mapping[str, blocks.Identifiability], assignment: folds.Folds,
             perturbation_rows: Sequence[Mapping[str, str]],
             de_rows: Sequence[Mapping[str, str]], record: Manifest,
             say: object) -> tuple[list[dict], list[dict]]:
    """Attribution over `F_pert` for each Level A outcome."""
    attribution_rows: list[dict] = []
    null_rows: list[dict] = []
    names = list(space.rows)
    fold = assignment.of(names)
    block_names = [b.name for b in checks[space.name].blocks]
    stratum_variables = {
        "basal_expression": space.column("basal_expression"),
        "n_cells": space.column("n_cells"),
        "median_total_umi": space.column("median_total_umi")}
    strata = nulls.build_strata(stratum_variables)
    for outcome, family in sorted(LEVEL_A_OUTCOMES.items()):
        values = _outcome_vector(outcome, perturbation_rows, args.phase1, args.metric, de_rows)
        if values is None:
            record.note(f"Level A outcome {outcome!r} is unavailable and was skipped")
            continue
        keep = np.isfinite(values)
        if keep.sum() < args.n_folds * 2:
            record.note(f"Level A outcome {outcome!r} has only {int(keep.sum())} finite rows "
                        "and was skipped")
            continue
        path = SeedPath.root(args.root_seed).then(phase="phase2", level="A", outcome=outcome)
        rows, nulls_for = _attribute(
            space=space, block_names=block_names, outcome=values, keep=keep, fold=fold,
            family=family, level="A", outcome_name=outcome, names=names, strata=strata,
            args=args, path=path)
        attribution_rows += rows
        null_rows += nulls_for
        say(f"     {outcome}: " + ", ".join(
            f"{r['block']} {r['delta_ll']:.1f}" for r in rows[:4]))
    return attribution_rows, null_rows


def _level_b(args: argparse.Namespace, index: CellIndex, profiles: Profiles,
             pert_space: features.Space, gene_space: features.Space, assignment: folds.Folds,
             de_rows: Sequence[Mapping[str, str]], record: Manifest,
             say: object) -> tuple[list[dict], list[dict]]:
    """Attribution over all three spaces for each Level B outcome.

    The gene axis is sampled rather than taken whole: the full 145 x 18 080 is 2.6 million rows,
    and each block null refits the model a thousand times. The sample is a seeded, fixed draw
    recorded in the manifest, so the result is reproducible and the reduction is visible.
    """
    attribution_rows: list[dict] = []
    null_rows: list[dict] = []
    names = list(pert_space.rows)
    path = SeedPath.root(args.root_seed).then(phase="phase2", level="B")
    gene_sample = np.sort(path.then(part="genes").generator().choice(
        len(profiles.genes), size=min(args.level_b_genes, len(profiles.genes)),
        replace=False))
    record.parameters["level_b_gene_sample"] = {"n": len(gene_sample),
                                                "of": len(profiles.genes),
                                                "seed_path": path.then(part="genes").text}
    control = profiles.mean[profiles.row(index.control_label)]
    pair_rows = len(names) * len(gene_sample)
    pert_repeat = np.repeat(np.arange(len(names)), len(gene_sample))
    gene_repeat = np.tile(gene_sample, len(names))
    signed = np.concatenate([profiles.mean[profiles.row(n)][gene_sample] - control[gene_sample]
                             for n in names])
    pair_values, pair_features, pair_block_of = features.pair_block(
        profiles, index.control_label, names, pert_repeat, gene_repeat)
    design_blocks: dict[str, np.ndarray] = {}
    for block in pert_space.blocks():
        columns = pert_space.block_columns(block)
        design_blocks[f"pert:{block}"] = pert_space.values[np.ix_(pert_repeat, columns)]
    for block in gene_space.blocks():
        columns = gene_space.block_columns(block)
        design_blocks[f"gene:{block}"] = gene_space.values[np.ix_(gene_repeat, columns)]
    for block in sorted(set(pair_block_of.values())):
        columns = [i for i, f in enumerate(pair_features) if pair_block_of[f] == block]
        design_blocks[f"pair:{block}"] = pair_values[:, columns]
    fold = assignment.of([names[i] for i in pert_repeat])
    strata = nulls.build_strata({
        "basal_expression": control[gene_repeat],
        "n_cells": pert_space.column("n_cells")[pert_repeat],
        "median_total_umi": pert_space.column("median_total_umi")[pert_repeat]})
    outcomes: dict[str, np.ndarray] = {"signed_effect": signed}
    if de_rows:
        indicator = {(r["target_gene"], r["gene"]): r["is_de"] == "true" for r in de_rows}
        gene_names = list(profiles.genes)
        outcomes["is_de"] = np.array(
            [float(indicator.get((names[p], gene_names[g]), False))
             for p, g in zip(pert_repeat, gene_repeat, strict=True)])
    for outcome, family in sorted(LEVEL_B_OUTCOMES.items()):
        if outcome not in outcomes:
            continue
        values = outcomes[outcome]
        keep = np.isfinite(values)
        rows, nulls_for = _attribute(
            space=None, block_names=sorted(design_blocks), outcome=values, keep=keep,
            fold=fold, family=family, level="B", outcome_name=outcome,
            names=[names[i] for i in pert_repeat], strata=strata, args=args,
            path=path.then(outcome=outcome), prebuilt=design_blocks)
        attribution_rows += rows
        null_rows += nulls_for
        say(f"     {outcome} over {pair_rows} pairs: " + ", ".join(
            f"{r['block']} {r['delta_ll']:.0f}" for r in rows[:4]))
    return attribution_rows, null_rows


def _attribute(space: features.Space | None, block_names: Sequence[str], outcome: np.ndarray,
               keep: np.ndarray, fold: np.ndarray, family: str, level: str,
               outcome_name: str, names: Sequence[str], strata: nulls.Strata,
               args: argparse.Namespace, path: SeedPath,
               prebuilt: Mapping[str, np.ndarray] | None = None) -> tuple[list[dict],
                                                                          list[dict]]:
    """Shapley-decompose the held-out log likelihood and test each block against its null."""
    columns_of: dict[str, np.ndarray] = {}
    if prebuilt is not None:
        columns_of = {name: np.asarray(values, dtype=np.float64)[keep]
                      for name, values in prebuilt.items()}
    elif space is not None:
        columns_of = {b: space.values[np.ix_(np.flatnonzero(keep), space.block_columns(b))]
                      for b in block_names}
    y = np.asarray(outcome, dtype=np.float64)[keep]
    f = np.asarray(fold, dtype=np.int64)[keep]
    cluster = np.asarray(names, dtype=object)[keep]
    usable = [b for b in block_names if columns_of.get(b) is not None
              and np.asarray(columns_of[b]).size and np.all(np.isfinite(columns_of[b]))]

    def value_of(subset: frozenset[str]) -> float:
        design = glm.design_matrix([columns_of[b] for b in sorted(subset)], len(y))
        return float(np.nansum(glm.heldout_log_likelihood(design, y, f, family)))

    values = shapley.decompose(usable, value_of, path.then(part="shapley"),
                               args.shapley_permutations)
    totals = shapley.total_improvement(value_of, usable)
    rows = []
    for item in values:
        per_row = _per_row_contribution(columns_of, item.block, usable, y, f, family)
        lo, hi = cluster_bootstrap_ci(per_row, cluster, args.bootstrap,
                                      path.then(part="bootstrap", block=item.block))
        rows.append({"level": level, "outcome": outcome_name,
                     "space": item.block.split(":")[0] if ":" in item.block else "pert",
                     "ci_lo": lo, "ci_hi": hi, "family": family, "n_rows": len(y),
                     "n_perturbations": len(set(cluster.tolist())),
                     "total_improvement": totals["improvement"],
                     "seed_path": path.then(block=item.block).text, **item.as_row()})
    null_rows = []
    for block in usable:
        observed = next((v.value for v in values if v.block == block), math.nan)
        original = columns_of[block]
        kept_index = strata.index[keep]
        strata_here = nulls.Strata(
            index=kept_index, n_strata=strata.n_strata, variables=strata.variables,
            movable=int(np.sum(np.bincount(kept_index,
                                           minlength=strata.n_strata)[kept_index] > 1)),
            n_bins=strata.n_bins)

        def permuted(j: int, block: str = block, original: np.ndarray = original,
                     strata_here: nulls.Strata = strata_here) -> float:
            # Every name the closure needs is bound as a default: a late-binding capture here
            # would test every block against the last block's strata and the last block's
            # columns, which would look like a working null and mean nothing.
            columns_of[block] = nulls.permute_within(
                original, strata_here, path.then(part="null", block=block, draw=j))
            try:
                return value_of(frozenset(usable)) - value_of(frozenset(usable) - {block})
            finally:
                columns_of[block] = original

        result = nulls.test_block(block, observed, permuted, strata_here, args.permutations)
        null_rows.append({"level": level, "outcome": outcome_name,
                          "seed_path": path.then(part="null", block=block).text,
                          **result.as_row()})
    return rows, null_rows


def _per_row_contribution(columns_of: Mapping[str, np.ndarray], block: str,
                          usable: Sequence[str], y: np.ndarray, fold: np.ndarray,
                          family: str) -> np.ndarray:
    """Each row's share of the improvement a block brings, for the cluster bootstrap.

    The row-level quantity is the difference in held-out log likelihood *of that row* between
    the full model and the full model without this block, which is what a cluster bootstrap over
    perturbations resamples. A row-level standard error of this quantity would be wrong; the
    bootstrap over clusters is what makes it usable.
    """
    full = glm.design_matrix([columns_of[b] for b in sorted(usable)], len(y))
    without = glm.design_matrix([columns_of[b] for b in sorted(set(usable) - {block})], len(y))
    out = np.zeros(len(y))
    for k in range(int(fold.max()) + 1 if len(fold) and fold.max() >= 0 else 0):
        test = fold == k
        train = (fold >= 0) & ~test
        if not test.any() or not train.any():
            continue
        a = glm.fit(full[train], y[train], family)
        b = glm.fit(without[train], y[train], family)
        out[test] = (glm.log_likelihood_rows(a, full[test], y[test])
                     - glm.log_likelihood_rows(b, without[test], y[test]))
    return out


if __name__ == "__main__":
    try:
        sys.exit(main())
    except VccError as error:
        print(f"error: {error}", file=sys.stderr)
        sys.exit(2)
