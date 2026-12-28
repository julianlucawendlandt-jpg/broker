"""The official differential-expression table, for Phase 2's DE outcomes.

Phase 2's Level B has two outcomes: the signed effect, and a differential-expression indicator.
The indicator must not be a second opinion about what is differentially expressed — the
challenge's own DES metric is defined on the scorer's DE call, so an indicator computed any
other way would attribute signal to features that predict *this analysis's* notion of DE rather
than the one the metric scores.

It is therefore obtained from the pinned scorer, through its public API: the evaluator is given
the real data on both sides and asked for the `de` profile, and the `real_de.csv` it writes is
the official table — pdex's Wilcoxon test against the non-targeting control with
Benjamini-Hochberg control at FDR 0.05, exactly as the challenge computes it.

The cost is one DE run over the whole dataset, which is why the table is written once and read
by every later step rather than recomputed per fold.
"""
from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

import numpy as np

from vcclib import scorer
from vcclib.adata import open_h5ad, read_rows, var_names
from vcclib.errors import ScorerFailed, VccError
from vcclib.index import CellIndex
from vcclib.manifest import Manifest
from vcclib.sparsity import assert_sparse
from vcclib.tables import write_table

#: Columns of `de_table.tsv`.
DE_COLUMNS = ("target_gene", "gene", "log2_fold_change", "p_value", "fdr", "is_de")

#: The FDR at which a gene counts as differentially expressed — the challenge's own threshold.
FDR_THRESHOLD = 0.05


def compute(source: str | Path, index: CellIndex, sorted_source: bool,
            num_threads: int = -1, max_cells_per_perturbation: int = 0) -> list[dict]:
    """Run the official DE over the dataset and return its rows.

    `max_cells_per_perturbation` caps how many cells each perturbation contributes, which
    bounds the cost of a run on the full dataset; 0 uses every cell. The cap is recorded, since
    a DE table computed on a subsample is a DE table computed on a subsample.
    """
    import anndata as ad
    import pandas as pd
    from cell_eval import MetricsEvaluator

    scorer.require_scorer()
    selection: list[np.ndarray] = []
    labels: list[np.ndarray] = []
    for name in index.perturbations:
        positions = index.positions(name)
        if max_cells_per_perturbation > 0 and len(positions) > max_cells_per_perturbation:
            step = len(positions) / max_cells_per_perturbation
            positions = positions[(np.arange(max_cells_per_perturbation) * step).astype(int)]
        selection.append(positions)
        labels.append(np.full(len(positions), name, dtype=object))
    positions = np.concatenate(selection)
    with open_h5ad(source) as handle:
        genes = var_names(handle)
        counts = read_rows(handle, index.rows_for(positions, sorted_source))
    adata = ad.AnnData(
        X=assert_sparse(counts, "de.compute"),
        obs=pd.DataFrame({scorer.PERT_COL: pd.Categorical(np.concatenate(labels).astype(str))},
                         index=pd.RangeIndex(len(positions)).astype(str)),
        var=pd.DataFrame(index=pd.Index(genes)))
    outdir = Path(tempfile.mkdtemp(prefix="cell-eval-de-"))
    try:
        evaluator = MetricsEvaluator(adata_pred=adata, adata_real=adata,
                                     control_pert=index.control_label,
                                     pert_col=scorer.PERT_COL, num_threads=num_threads,
                                     outdir=str(outdir))
        evaluator.compute(profile="de", write_csv=False, break_on_error=False)
        table = outdir / "real_de.csv"
        if not table.exists():
            raise ScorerFailed("cell-eval de", f"no real_de.csv in {outdir}")
        return _read(table)
    finally:
        shutil.rmtree(outdir, ignore_errors=True)


def _read(path: Path) -> list[dict]:
    """`real_de.csv` as this analysis's rows."""
    import polars as pl

    frame = pl.read_csv(path)
    columns = {c.lower(): c for c in frame.columns}
    target = columns.get("target", columns.get("target_gene"))
    feature = columns.get("feature", columns.get("gene"))
    lfc = columns.get("log2_fold_change")
    pvalue = columns.get("p_value", columns.get("pval"))
    fdr = columns.get("fdr", columns.get("padj"))
    missing = [n for n, c in (("target", target), ("feature", feature),
                              ("log2_fold_change", lfc), ("fdr", fdr)) if c is None]
    if missing:
        raise ScorerFailed(str(path), f"the official DE table lacks {missing}; it has "
                                      f"{list(frame.columns)}")
    return [{"target_gene": str(row[target]), "gene": str(row[feature]),
             "log2_fold_change": float(row[lfc]) if row[lfc] is not None else float("nan"),
             "p_value": (float(row[pvalue]) if pvalue and row[pvalue] is not None
                         else float("nan")),
             "fdr": float(row[fdr]) if row[fdr] is not None else float("nan"),
             "is_de": bool(row[fdr] is not None and float(row[fdr]) < FDR_THRESHOLD)}
            for row in frame.iter_rows(named=True)]


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="phase2_attribution.de", description=__doc__,
                                    formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--phase0", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--sorted-source", action="store_true")
    parser.add_argument("--num-threads", type=int, default=-1)
    parser.add_argument("--max-cells-per-perturbation", type=int, default=0,
                        help="cap each perturbation's contribution; 0 uses every cell")
    parser.add_argument("--quiet", action="store_true")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    index = CellIndex.load(Path(args.phase0) / "cell_index.npz")
    record = Manifest.start("phase2_de", 0, {
        "source": args.source, "phase0": args.phase0,
        "max_cells_per_perturbation": args.max_cells_per_perturbation,
        "fdr_threshold": FDR_THRESHOLD,
        "scorer_pin": f"{scorer.PINNED_PACKAGE}=={scorer.PINNED_VERSION}"})
    if not args.quiet:
        print("running the official differential expression ...", flush=True)
    with record.timed("de"):
        rows = compute(args.source, index, args.sorted_source, args.num_threads,
                       args.max_cells_per_perturbation)
    path = write_table(out / "de_table.tsv", DE_COLUMNS, rows, sort_by=("target_gene", "gene"))
    record.add_output("de_table.tsv", path)
    record.note(f"{sum(r['is_de'] for r in rows)} of {len(rows)} pairs are differentially "
                f"expressed at FDR < {FDR_THRESHOLD}")
    record.write(out / "manifest_de.json")
    if not args.quiet:
        print(f"wrote {path} with {len(rows)} rows", flush=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except VccError as error:
        print(f"error: {error}", file=sys.stderr)
        sys.exit(2)
