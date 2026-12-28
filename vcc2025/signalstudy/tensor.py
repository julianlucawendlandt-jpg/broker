"""Layer 3: the counts tensor, and the basal statistics taken from the same pass.

The tensor is `(2, n_units, n_bins)` of int64: for each of the two split halves, each
perturbation's summed raw UMI counts over genes. A pseudobulk profile is a multinomial over
genes and UMIs are its reads, which is exactly the shape `objectives.cross_rep_gain` scores, so
the objective applies without modification.

**The two halves are Phase 1's.** The recoverability study split every perturbation's cells into
disjoint, equal halves stratified on guide, batch and depth quartile, and derived the split from
one root seed through a named seed path. It persisted its scores but not the assignments, so the
halves are regenerated here from the same `vcclib.splits.stratified_halves` under the same seed
path (`phase1/scheme=cells/rep=<replicate>/pert=<gene>`). That is a reconstruction, not a second
split, and `REPLICATE_SOURCE` records it for the manifest.

Controls are not units. The pooled distribution across the perturbations is the baseline every
gain is measured against, which is the reference role the controls would otherwise play; mixing
both would mean two baselines. The control cells are read all the same, because the target
gene's basal dispersion and detection rate are pre-registered attributes and they are properties
of the control cells.

The tensor is built once and persisted: every candidate afterwards is an einsum over it.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from core.types import content_hash

from vcclib import adata, pseudobulk, splits
from vcclib.errors import DataContractError
from vcclib.index import CellIndex
from vcclib.progress import Say
from vcclib.seeds import SeedPath
from vcclib.sparsity import assert_sparse

#: How the two replicates were obtained, recorded in the manifest so the write-up does not have
#: to guess which of the specification's two allowances was taken.
REPLICATE_SOURCE = ("regenerated from vcclib.splits.stratified_halves under the Phase 1 seed "
                    "path; Phase 1 persisted scores but not split assignments")

#: The replicate ids of the two halves, in tensor order.
REPLICATE_IDS = ("half_a", "half_b")

#: Rows read from the matrix at once while scanning the control cells.
CONTROL_BLOCK = 4096


@dataclass(frozen=True)
class BasalStats:
    """Per-gene properties of the control cells: the mean normalised log expression, its
    variance across cells, and the share of cells detecting the gene."""

    gene_names: np.ndarray
    mean: np.ndarray
    dispersion: np.ndarray
    detection_rate: np.ndarray
    n_cells: int
    target_sum: float

    def of(self, gene: str) -> tuple[float, float, float]:
        """(mean, dispersion, detection rate) of one gene; NaN three times if unmeasured."""
        at = np.flatnonzero(self.gene_names == gene)
        if not len(at):
            return (float("nan"),) * 3
        j = int(at[0])
        return float(self.mean[j]), float(self.dispersion[j]), float(self.detection_rate[j])

    def save(self, path: str | Path) -> Path:
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        temporary = out.with_suffix(out.suffix + ".tmp")
        with temporary.open("wb") as handle:
            np.savez_compressed(handle, gene_names=self.gene_names, mean=self.mean,
                                dispersion=self.dispersion,
                                detection_rate=self.detection_rate,
                                scalars=np.array([self.n_cells, self.target_sum],
                                                 dtype=np.float64))
        temporary.replace(out)
        return out

    @classmethod
    def load(cls, path: str | Path) -> BasalStats:
        with np.load(Path(path), allow_pickle=False) as data:
            scalars = data["scalars"]
            return cls(gene_names=np.asarray(data["gene_names"], dtype=str),
                       mean=data["mean"], dispersion=data["dispersion"],
                       detection_rate=data["detection_rate"],
                       n_cells=int(scalars[0]), target_sum=float(scalars[1]))


@dataclass(frozen=True)
class CountsTensor:
    """The counts every candidate is scored against."""

    counts: np.ndarray                  # (2, n_units, n_bins) int64
    unit_keys: tuple[str, ...]
    #: What a bin is depends on the mapping: the measured genes when the units are
    #: perturbations, the perturbations when the units are genes.
    bin_names: tuple[str, ...]
    replicate_ids: tuple[str, ...] = REPLICATE_IDS
    cells_per_half: tuple[int, ...] = ()
    discarded: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        counts = np.asarray(self.counts, dtype=np.int64)
        if counts.shape != (len(self.replicate_ids), len(self.unit_keys),
                            len(self.bin_names)):
            raise DataContractError([
                f"counts {counts.shape} is not (replicates, units, genes) = "
                f"({len(self.replicate_ids)}, {len(self.unit_keys)}, {len(self.bin_names)})"])
        counts.setflags(write=False)
        object.__setattr__(self, "counts", counts)

    @property
    def digest(self) -> str:
        """A content hash of the tensor, for the provenance record: a candidate's recorded score
        is only reproducible against the tensor it was computed on."""
        return content_hash({"shape": list(self.counts.shape),
                             "units": list(self.unit_keys),
                             "bins_digest": content_hash(list(self.bin_names)),
                             "sum": int(self.counts.sum()),
                             "bytes": content_hash(self.counts.tobytes().hex())})

    @property
    def reads(self) -> int:
        return int(self.counts.sum())

    def save(self, path: str | Path) -> Path:
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        temporary = out.with_suffix(out.suffix + ".tmp")
        with temporary.open("wb") as handle:
            np.savez_compressed(handle, counts=self.counts,
                                unit_keys=np.array(self.unit_keys, dtype=str),
                                bin_names=np.array(self.bin_names, dtype=str),
                                replicate_ids=np.array(self.replicate_ids, dtype=str),
                                cells_per_half=np.array(self.cells_per_half, dtype=np.int64),
                                discarded=np.array(self.discarded, dtype=np.int64))
        temporary.replace(out)
        return out

    @classmethod
    def load(cls, path: str | Path) -> CountsTensor:
        with np.load(Path(path), allow_pickle=False) as data:
            return cls(counts=data["counts"],
                       unit_keys=tuple(str(k) for k in data["unit_keys"]),
                       bin_names=tuple(str(g) for g in data["bin_names"]),
                       replicate_ids=tuple(str(r) for r in data["replicate_ids"]),
                       cells_per_half=tuple(int(v) for v in data["cells_per_half"]),
                       discarded=tuple(int(v) for v in data["discarded"]))


def split_path(root_seed: int, perturbation: str, replicate: int = 0,
               scheme: str = "cells") -> SeedPath:
    """The seed path Phase 1 drew this perturbation's split from.

    Written out rather than imported because it is a contract between two studies: if Phase 1's
    path construction ever changes, this function is where the two part company, and the test
    that pins it is `tests/test_tensor.py::test_split_path_matches_phase1`.
    """
    return (SeedPath.root(root_seed).then(phase="phase1", scheme=scheme)
            .then(rep=replicate).then(pert=perturbation))


def build(index: CellIndex, source: str | Path, perturbations: Sequence[str], *,
          root_seed: int, replicate: int = 0, sorted_source: bool = True,
          say: Say = lambda _: None) -> tuple[CountsTensor, BasalStats]:
    """One pass over the matrix: the tensor and the control cells' per-gene statistics."""
    names = [str(p) for p in perturbations]
    with adata.open_h5ad(source) as handle:
        genes = adata.var_names(handle)
        counts = np.zeros((2, len(names), len(genes)), dtype=np.int64)
        per_half, discarded = [], []
        for position, name in enumerate(names):
            positions = index.positions(name)
            halves = splits.stratified_halves(
                positions, index.guide.of(positions), index.batch.of(positions),
                index.total_umi[positions], split_path(root_seed, name, replicate))
            halves.check_disjoint()
            for side, rows in enumerate((halves.a, halves.b)):
                block = adata.read_rows(handle, index.rows_for(rows, sorted_source))
                counts[side, position] = _column_sums(block, name)
            per_half.append(halves.size)
            discarded.append(halves.discarded)
            if (position + 1) % 25 == 0 or position + 1 == len(names):
                say(f"     tensor: {position + 1}/{len(names)} perturbations")
        basal = _basal(handle, index, say)
    tensor = CountsTensor(counts=counts, unit_keys=tuple(names),
                          bin_names=tuple(str(g) for g in genes),
                          cells_per_half=tuple(per_half), discarded=tuple(discarded))
    say(f"     tensor: {tensor.counts.shape}, {tensor.reads:,} reads, digest "
        f"{tensor.digest[:12]}")
    return tensor, basal


def _column_sums(block: object, where: str) -> np.ndarray:
    """A half's summed counts over genes, asserted to be whole numbers.

    The objective is multinomial over reads, so a normalised or log-transformed matrix would
    give a number that looks like a gain and means nothing. The assertion is the cheapest place
    to catch a source that is not raw counts.
    """
    matrix = assert_sparse(block, f"tensor.{where}")
    sums = np.asarray(matrix.sum(axis=0), dtype=np.float64).ravel()
    if not np.allclose(sums, np.round(sums), rtol=0, atol=1e-6):
        raise DataContractError([f"{where}: the matrix is not raw integer counts, so a "
                                 "multinomial gain over it would be meaningless"])
    return np.round(sums).astype(np.int64)


def _basal(handle: object, index: CellIndex, say: Say) -> BasalStats:
    """The control cells' per-gene mean, dispersion and detection rate, accumulated block by
    block so the 38k x 18k control matrix is never held at once.

    `target_sum` is fixed from the controls' median depth and passed to every block, because the
    median of a block is not the median of the pool and two blocks normalised to different
    targets do not add up.
    """
    rows = index.rows_for(index.positions(index.control_label), True)
    genes = adata.var_names(handle)
    totals = index.total_umi[index.positions(index.control_label)]
    target = float(np.median(totals[totals > 0])) if np.any(totals > 0) else 1.0
    total = np.zeros(len(genes))
    squares = np.zeros(len(genes))
    detected = np.zeros(len(genes))
    for start in range(0, len(rows), CONTROL_BLOCK):
        block = adata.read_rows(handle, rows[start:start + CONTROL_BLOCK])
        scaled = pseudobulk.normalise_log1p(block, target)
        total += np.asarray(scaled.sum(axis=0), dtype=np.float64).ravel()
        squared = scaled.copy()
        squared.data = squared.data ** 2
        squares += np.asarray(squared.sum(axis=0), dtype=np.float64).ravel()
        present = block.copy()
        present.data = np.ones_like(present.data)
        detected += np.asarray(present.sum(axis=0), dtype=np.float64).ravel()
        say(f"     basal: {min(start + CONTROL_BLOCK, len(rows))}/{len(rows)} control cells")
    n = max(len(rows), 1)
    mean = total / n
    return BasalStats(gene_names=np.asarray(genes, dtype=str), mean=mean,
                      dispersion=np.maximum(squares / n - mean ** 2, 0.0),
                      detection_rate=detected / n, n_cells=len(rows), target_sum=target)
