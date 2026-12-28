"""Layer 4: the two mappings, each as a tensor and a table of attribute values.

The framework's objective scores a grouping of units by how well it predicts those units' bin
profiles. Perturb-seq admits that shape twice:

* **perturbations as units, genes as bins** — which properties of a knocked-down gene predict the
  profile its knockdown produces. This is the study's question.
* **genes as units, perturbations as bins** — which properties of a readout gene determine which
  perturbations move it. A different question, and the one the specification calls a second
  mapping worth one run. It needs no new tensor: the same counts transposed.

Both are assembled here so that `run` holds no knowledge of either, and so that the unit order,
which `dataset.build` requires to be sorted and which `data_of` silently trusts, is produced in
one place.

**The blind spot both share.** Neither mapping can express a property of a (perturbation, gene)
*pair* — co-expression with the target, shared complex membership, a known regulatory edge —
because a pair is not a unit of either. A large part of the biology plausibly sits there. It
needs a reshaped design and is not covered by anything in this package.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from vcclib.errors import DataContractError
from vcclib.index import CellIndex

from . import attributes as pre
from .annotations import Annotations
from .tensor import BasalStats, CountsTensor

#: Fewest pooled reads a gene needs to be a unit of the transposed mapping. A gene with fewer
#: reads than bins has a profile that is mostly zeros, and a grouping of such genes is a grouping
#: of sampling noise. One read per bin is the weakest defensible floor and is recorded as such.
MIN_GENE_READS = 145


def _check_lengths(values: Mapping[str, Sequence[object]], n_units: int) -> None:
    """Every attribute must hold exactly one value per unit.

    An attribute assembled from an external file is the one place where a column of the wrong
    length can arise, and a silent misalignment here would be scored as signal.
    """
    wrong = {name: len(column) for name, column in values.items() if len(column) != n_units}
    if wrong:
        raise DataContractError(
            [f"attribute {name!r} holds {found} values, not one per unit ({n_units})"
             for name, found in sorted(wrong.items())])


@dataclass(frozen=True)
class Inputs:
    """What a run is built from: the counts, the attribute values per unit, and the frozen list
    those values answer to."""

    tensor: CountsTensor
    values: Mapping[str, Sequence[object]]
    declared: tuple[pre.Attribute, ...]
    mapping: str
    notes: tuple[str, ...] = ()


def perturbations(tensor: CountsTensor, basal: BasalStats, index: CellIndex,
                  table: Mapping[str, Mapping[str, str]],
                  annotation: Annotations | None = None) -> Inputs:
    """The study's mapping: one unit per perturbation.

    `table` is Phase 0's `perturbations.tsv` keyed by target gene. Five attributes are read from
    it, two are taken from the control cells and one from the cell index; a unit missing from the
    table is a contract failure rather than a missing value, because the tensor was built from
    the same list.
    """
    keys = tensor.unit_keys
    missing = [k for k in keys if k not in table]
    if missing:
        raise KeyError(f"{len(missing)} units are absent from perturbations.tsv, first "
                       f"{missing[0]!r}")
    stats = {key: basal.of(key) for key in keys}
    batches = dominant_batch(index, keys)
    values: dict[str, Sequence[object]] = {
        "knockdown_efficacy": [float(table[k]["knockdown_log2_fold_change"]) for k in keys],
        "target_basal_expression": [float(table[k]["basal_expression"]) for k in keys],
        "target_basal_dispersion": [stats[k][1] for k in keys],
        "target_detection_rate": [stats[k][2] for k in keys],
        "cells_per_perturbation": [float(table[k]["n_cells"]) for k in keys],
        "median_depth": [float(table[k]["median_total_umi"]) for k in keys],
        "dominant_batch": [batches[k] for k in keys],
        "effect_magnitude": [float(table[k]["effect_l2"]) for k in keys],
    }
    notes = []
    for name in ("target_basal_dispersion", "target_detection_rate"):
        unmeasured = sum(1 for v in values[name] if not np.isfinite(float(v)))
        if unmeasured:
            notes.append(f"{name}: {unmeasured} targets are not in the var index, so the "
                         "attribute could not be measured for them")
    found = annotation or Annotations.empty()
    values.update(found.values)
    notes.extend(found.notes)
    _check_lengths(values, len(keys))
    return Inputs(tensor=tensor, values=values,
                  declared=pre.annotated("perturbations", list(found.values)),
                  mapping="perturbations", notes=tuple(notes))


def dominant_batch(index: CellIndex, keys: Sequence[str]) -> dict[str, str]:
    """The batch holding most of each perturbation's cells.

    A perturbation's cells are spread over many batches in this design, so the modal batch is a
    weak summary; it is the pre-registered attribute all the same, and the encoding's support
    rule is what decides whether it carries enough units per level to be scored at all.
    """
    out = {}
    for key in keys:
        codes = index.batch.of(index.positions(key))
        counts = np.bincount(np.asarray(codes, dtype=np.int64),
                             minlength=len(index.batch.levels))
        out[key] = str(index.batch.levels[int(np.argmax(counts))])
    return out


def genes(tensor: CountsTensor, basal: BasalStats,
          min_reads: int = MIN_GENE_READS,
          annotation: Annotations | None = None) -> Inputs:
    """The transposed mapping: one unit per measured gene, one bin per perturbation.

    The counts are the same reads seen the other way round, so no second pass over the matrix is
    needed. Genes below `min_reads` pooled reads are left out, and the number left out is a note
    rather than a silent filter.
    """
    pooled = np.asarray(tensor.counts.sum(axis=(0, 1)), dtype=np.int64)
    measured = {str(g) for g in basal.gene_names}
    keep = sorted(name for name, reads in zip(tensor.bin_names, pooled, strict=True)
                  if reads >= int(min_reads) and name in measured)
    at = {name: j for j, name in enumerate(tensor.bin_names)}
    columns = [at[name] for name in keep]
    transposed = CountsTensor(
        counts=np.ascontiguousarray(tensor.counts[:, :, columns].transpose(0, 2, 1)),
        unit_keys=tuple(keep), bin_names=tuple(tensor.unit_keys),
        replicate_ids=tensor.replicate_ids, cells_per_half=tensor.cells_per_half,
        discarded=tensor.discarded)
    stats = {name: basal.of(name) for name in keep}
    share = pooled[columns] / max(int(pooled.sum()), 1)
    values: dict[str, Sequence[object]] = {
        "gene_basal_expression": [stats[n][0] for n in keep],
        "gene_basal_dispersion": [stats[n][1] for n in keep],
        "gene_detection_rate": [stats[n][2] for n in keep],
        "gene_pooled_abundance": [float(v) for v in share],
    }
    dropped = len(tensor.bin_names) - len(keep)
    notes = [f"{dropped} of {len(tensor.bin_names)} genes hold fewer than {min_reads} pooled "
             f"reads or are absent from the control statistics, and are not units"]
    found = (annotation or Annotations.empty()).take(columns)
    values.update(found.values)
    notes.extend(found.notes)
    _check_lengths(values, len(keep))
    return Inputs(tensor=transposed, values=values,
                  declared=pre.annotated("genes", list(found.values)),
                  mapping="genes", notes=tuple(notes))


def read_perturbation_table(path: str) -> dict[str, dict[str, str]]:
    """Phase 0's `perturbations.tsv`, keyed by target gene."""
    from vcclib.tables import read_table
    return {row["target_gene"]: row for row in read_table(path)}
