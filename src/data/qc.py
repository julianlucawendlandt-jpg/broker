"""Layer 1: unit and read accounting into a QCReport, and the QC tables."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from .contracts import ACCOUNT_FIELDS, ContractViolation, Drop, QCReport, ReadAccount

UNITS_COLUMNS = ("dataset", "unit_id", "reason")
READS_COLUMNS = ("dataset", "replicate", "channel", *ACCOUNT_FIELDS, "median_reads",
                 "mean_reads")


def report(n_annotated: int, drops: Sequence[Drop], accounts: Mapping[tuple, ReadAccount],
           ds: Any) -> QCReport:
    """QCReport of a build. ContractViolation listing every account that is not conserved or
    whose assigned count differs from the sum of that (replicate, channel)'s arrays in ds.

    depth[replicate] = (median, mean) over kept units of the unit's reads, summed over channels
    (docs/DATA_SPEC_CHANGES.md, DS-06)."""
    problems = []
    for key, acc in accounts.items():
        if not acc.is_conserved:
            problems.append(f"reads {key}: account not conserved ({acc})")
        arrays = ds.counts.get(tuple(key))
        held = sum(int(np.asarray(a).sum()) for a in arrays) if arrays is not None else None
        if held != acc.assigned:
            problems.append(f"reads {key}: {acc.assigned} assigned, {held} in the dataset")
    if problems:
        raise ContractViolation(problems)
    depth = {}
    for r in ds.replicates:
        per_unit = sum((ds.totals(r.id, ch).astype(np.float64) for ch in ds.channels),
                       np.zeros(len(ds.units)))
        depth[r.id] = ((float(np.median(per_unit)), float(np.mean(per_unit))) if len(per_unit)
                       else (float("nan"), float("nan")))
    return QCReport(units_annotated=int(n_annotated), units_kept=len(ds.units),
                    drops=tuple(sorted(drops, key=lambda d: d.unit_id)),
                    reads=dict(accounts), depth=depth)


def tables(qc: QCReport, dataset_id: str) -> dict[str, list[tuple]]:
    """{"qc_units": (dataset, unit_id, reason) sorted by unit id, "qc_reads": (dataset,
    replicate, channel, total, assigned, out_of_window, unknown_unit, dropped_unit,
    median_reads, mean_reads) in report order}."""
    units = [(dataset_id, d.unit_id, d.reason) for d in sorted(qc.drops, key=lambda d: d.unit_id)]
    reads = [(dataset_id, rep, ch, *(getattr(acc, f) for f in ACCOUNT_FIELDS),
              *qc.depth.get(rep, (None, None)))
             for (rep, ch), acc in qc.reads.items()]
    return {"qc_units": units, "qc_reads": reads}
