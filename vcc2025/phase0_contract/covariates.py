"""Per-cell covariates and per-perturbation profiles, from two streaming passes.

The released training file's `obs` carries only `target_gene`, `guide_id` and `batch`. Every
depth and quality covariate the stratification needs is therefore computed here, from the count
matrix, and recorded in the data report as *computed* rather than read. A covariate this
analysis derived is one this analysis can have derived wrongly, and a reader is entitled to
know which is which.

Two passes, because the second needs a number the first produces:

1. **Depth and quality.** Total UMI, genes detected and mitochondrial fraction per cell, and
   the total count of every gene. The median total UMI over all cells falls out of this, and
   that is the target the scorer's own normalisation uses; the gene totals are what the
   cell-cycle control sets are matched on.
2. **Profiles and cell cycle.** With that target fixed, the sum, the sum of squares and the
   detection count of every (perturbation, gene) pair, in normalised log1p units. Three
   matrices of 151 x 18 080 float64 — 22 MB each — from which the mean profile, the dispersion
   and the detection rate of every perturbation follow. This is what Phase 2's gene and pair
   feature spaces are built on, and it costs one pass rather than one pass per feature. The
   same pass scores each cell for S and G2/M phase.

Neither pass holds more than one block of cells at a time.
"""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import numpy as np
from scipy import sparse

from vcclib.adata import BLOCK_ROWS, assert_sparse, iter_row_blocks, open_h5ad
from vcclib.parallel import check_memory
from vcclib.pseudobulk import EPSILON
from vcclib.seeds import SeedPath

from .artifacts import CellScan, CycleScores, Profiles

#: Gene-name prefixes that mark the mitochondrial genes of the human reference.
MITO_PREFIXES = ("MT-",)

#: S-phase and G2/M markers (Tirosh et al. 2016), the list scanpy ships. The score of a set is
#: its mean normalised log1p expression *minus* that of an expression-matched control set, as
#: `scanpy.tl.score_genes` defines it. The correction is what makes the score centre near zero
#: and the phase call meaningful: without it every cell scores well above any fixed threshold,
#: because the markers are simply expressed. The score is a descriptive covariate — no split
#: and no null is stratified on it.
S_GENES = ("MCM5", "PCNA", "TYMS", "FEN1", "MCM2", "MCM4", "RRM1", "UNG", "GINS2", "MCM6",
           "CDCA7", "DTL", "PRIM1", "UHRF1", "CENPU", "HELLS", "RFC2", "RPA2", "NASP",
           "RAD51AP1", "GMNN", "WDR76", "SLBP", "CCNE2", "UBR7", "POLD3", "MSH2", "ATAD2",
           "RAD51", "RRM2", "CDC45", "CDC6", "EXO1", "TIPIN", "DSCC1", "BLM", "CASP8AP2",
           "USP1", "CLSPN", "POLA1", "CHAF1B", "BRIP1", "E2F8")
G2M_GENES = ("HMGB2", "CDK1", "NUSAP1", "UBE2C", "BIRC5", "TPX2", "TOP2A", "NDC80", "CKS2",
             "NUF2", "CKS1B", "MKI67", "TMPO", "CENPF", "TACC3", "PIMREG", "SMC4", "CCNB2",
             "CKAP2L", "CKAP2", "AURKB", "BUB1", "KIF11", "ANP32E", "TUBB4B", "GTSE1", "KIF20B",
             "HJURP", "CDCA3", "JPT1", "CDC20", "TTK", "CDC25C", "KIF2C", "RANGAP1", "NCAPD2",
             "DLGAP5", "CDCA2", "CDCA8", "ECT2", "KIF23", "HMMR", "AURKA", "PSRC1", "ANLN",
             "LBR", "CKAP5", "CENPE", "CTCF", "NEK2", "G2E3", "GAS2L3", "CBX5", "CENPA")

#: Expression bins the control genes are matched on, and control genes drawn per marker gene.
#: scanpy's defaults.
CYCLE_BINS = 25
CYCLE_CONTROL_SIZE = 50


def gene_mask(genes: Sequence[str], wanted: Sequence[str]) -> np.ndarray:
    """A boolean mask over `genes` selecting those in `wanted` (exact, case-sensitive)."""
    return np.isin(np.asarray(genes, dtype=str), np.asarray(wanted, dtype=str))


def mito_mask(genes: Sequence[str], prefixes: Sequence[str] = MITO_PREFIXES) -> np.ndarray:
    """A mask over `genes` selecting the mitochondrial ones, by name prefix."""
    names = np.asarray(genes, dtype=str)
    out = np.zeros(len(names), dtype=bool)
    for prefix in prefixes:
        out |= np.char.startswith(names, prefix)
    return out


def scan_cells(source: str | Path, genes: Sequence[str],
               block_rows: int = BLOCK_ROWS) -> CellScan:
    """The first pass: depth and quality per cell, and the total count of every gene."""
    mito = mito_mask(genes)
    totals: list[np.ndarray] = []
    detected: list[np.ndarray] = []
    mito_share: list[np.ndarray] = []
    gene_total = np.zeros(len(genes), dtype=np.float64)
    with open_h5ad(source) as handle:
        for _start, block in iter_row_blocks(handle, block_rows=block_rows):
            matrix = assert_sparse(block, "covariates.scan_cells").astype(np.float64)
            total = np.asarray(matrix.sum(axis=1), dtype=np.float64).ravel()
            totals.append(total)
            detected.append(np.diff(matrix.indptr).astype(np.int64))
            mito_share.append(np.asarray(matrix[:, mito].sum(axis=1),
                                         dtype=np.float64).ravel()
                              / np.maximum(total, EPSILON))
            gene_total += np.asarray(matrix.sum(axis=0), dtype=np.float64).ravel()
            check_memory("covariates.scan_cells")
    return CellScan(total_umi=np.concatenate(totals),
                    n_genes_detected=np.concatenate(detected),
                    mito_fraction=np.concatenate(mito_share), gene_total=gene_total)


def control_gene_sets(genes: Sequence[str], gene_total: np.ndarray, markers: Sequence[str],
                      seed_path: SeedPath, n_bins: int = CYCLE_BINS,
                      control_size: int = CYCLE_CONTROL_SIZE) -> np.ndarray:
    """A mask over `genes` selecting an expression-matched control set for `markers`.

    Genes are binned by total expression; for each marker gene, `control_size` genes are drawn
    from its own bin. Matching on expression is the point: without it the control set is mostly
    lowly expressed genes and the "correction" subtracts a constant rather than the expression
    level the marker set sits at.
    """
    names = np.asarray(genes, dtype=str)
    marker = gene_mask(names, markers)
    if not marker.any():
        return np.zeros(len(names), dtype=bool)
    ranks = np.argsort(np.argsort(np.asarray(gene_total, dtype=np.float64)))
    bins = (ranks * int(n_bins) // max(len(names), 1)).astype(np.int64)
    generator = seed_path.generator()
    chosen: set[int] = set()
    for bin_id, wanted in zip(*np.unique(bins[marker], return_counts=True), strict=True):
        pool = np.flatnonzero((bins == bin_id) & ~marker)
        if len(pool) == 0:
            continue
        draw = min(len(pool), int(wanted) * int(control_size))
        chosen.update(int(i) for i in generator.choice(pool, size=draw, replace=False))
    out = np.zeros(len(names), dtype=bool)
    out[sorted(chosen)] = True
    return out


def accumulate_profiles(source: str | Path, perturbation_of: np.ndarray,
                        genes: Sequence[str], target_sum: float, gene_total: np.ndarray,
                        seed_path: SeedPath,
                        block_rows: int = BLOCK_ROWS) -> tuple[Profiles, CycleScores]:
    """The second pass: per-perturbation profiles, and each cell's cell-cycle scores.

    `perturbation_of` is each cell's perturbation, in the file's row order. The two results
    share the pass because both need the same normalised log1p values and neither is worth a
    second read of 15 GB.
    """
    labels = np.asarray(perturbation_of, dtype=str)
    names, codes = np.unique(labels, return_inverse=True)
    n_pert, n_genes = len(names), len(genes)
    total = np.zeros((n_pert, n_genes), dtype=np.float64)
    squares = np.zeros((n_pert, n_genes), dtype=np.float64)
    present = np.zeros((n_pert, n_genes), dtype=np.float64)
    cells = np.bincount(codes, minlength=n_pert).astype(np.int64)
    s_set, g2m_set = gene_mask(genes, S_GENES), gene_mask(genes, G2M_GENES)
    s_control = control_gene_sets(genes, gene_total, S_GENES, seed_path.then(set="s"))
    g2m_control = control_gene_sets(genes, gene_total, G2M_GENES, seed_path.then(set="g2m"))
    s_scores: list[np.ndarray] = []
    g2m_scores: list[np.ndarray] = []
    with open_h5ad(source) as handle:
        for start, block in iter_row_blocks(handle, block_rows=block_rows):
            matrix = assert_sparse(block, "covariates.accumulate_profiles").astype(np.float64)
            totals = np.asarray(matrix.sum(axis=1), dtype=np.float64).ravel()
            scaled = sparse.diags(target_sum / np.maximum(totals, EPSILON)) @ matrix
            scaled.data = np.log1p(scaled.data)
            block_codes = codes[start:start + matrix.shape[0]]
            _add_grouped(total, scaled, block_codes)
            squared = scaled.copy()
            squared.data = squared.data ** 2
            _add_grouped(squares, squared, block_codes)
            indicator = scaled.copy()
            indicator.data = np.ones_like(indicator.data)
            _add_grouped(present, indicator, block_codes)
            s_scores.append(_set_mean(scaled, s_set) - _set_mean(scaled, s_control))
            g2m_scores.append(_set_mean(scaled, g2m_set) - _set_mean(scaled, g2m_control))
            check_memory("covariates.accumulate_profiles")
    divisor = np.maximum(cells, 1)[:, None].astype(np.float64)
    mean = total / divisor
    variance = np.maximum(squares / divisor - mean ** 2, 0.0)
    profiles = Profiles(perturbations=tuple(str(v) for v in names),
                        genes=tuple(str(g) for g in genes), mean=mean, variance=variance,
                        detection=present / divisor, n_cells=cells,
                        target_sum=float(target_sum))
    control_names = tuple(str(g) for g, keep in zip(genes, s_control | g2m_control, strict=True)
                          if keep)
    cycle = CycleScores(s_score=np.concatenate(s_scores), g2m_score=np.concatenate(g2m_scores),
                        control_genes=control_names)
    return profiles, cycle


def _add_grouped(into: np.ndarray, matrix: sparse.csr_matrix, codes: np.ndarray) -> None:
    """Add each row of `matrix` into the row of `into` its code names."""
    groups = np.unique(codes)
    for code in groups:
        rows = np.flatnonzero(codes == code)
        into[code] += np.asarray(matrix[rows].sum(axis=0), dtype=np.float64).ravel()


def _set_mean(matrix: sparse.csr_matrix, mask: np.ndarray) -> np.ndarray:
    """The mean value over the masked genes, per cell."""
    if not mask.any():
        return np.zeros(matrix.shape[0], dtype=np.float64)
    return (np.asarray(matrix[:, mask].sum(axis=1), dtype=np.float64).ravel()
            / float(mask.sum()))


