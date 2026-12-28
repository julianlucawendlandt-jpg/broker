"""The scoring arena: stratified split halves, the subsample ladder, and one scorer call each.

For one replicate the whole dataset is split once — every perturbation into `A_p` and `B_p`,
the control pool into `A_0` and `B_0` — and then scored at each rung of a nested subsample
ladder. At rung `m` the prediction is the first `m` cells of each `A_p` and the truth the first
`m` cells of each `B_p`, each side carrying its own control half. One scorer call per rung
covers every perturbation at once, because the discrimination metric has no value for a
perturbation in isolation.

**Why the parallel unit here is the arena job and not the perturbation.** The engineering plan
calls for one task per perturbation, and that is right for everything that can be computed per
perturbation — the slices, the profiles, the summaries. It cannot be right for the arena: the
spec itself establishes that PDS is a discrimination metric whose value for `p` depends on the
other perturbations' truths, so the smallest scorable object is a complete submission. Phase 1
therefore parallelises over (replicate, rung) jobs, each of which is self-contained, builds its
own slices from the persisted index, and shares no state.

**The cells-per-side budget.** The pinned scorer densifies its input to compute pseudobulk
(`cell_eval._types._anndata._bulk_anndata` calls `.toarray()`), so one call costs memory
proportional to cells x genes, not to non-zeros. With 18 080 genes that is about 145 kB per
cell per dense copy, and the scorer holds two. The ladder's rungs are therefore capped by a
measured budget rather than by hope; `phase1_ceiling.calibrate` measures it on the machine the
analysis runs on, and `plan` records which rungs the budget removed.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from vcclib import arena, splits
from vcclib.index import CellIndex
from vcclib.scorer import METRIC_KEYS, Scorer, ScoreTable
from vcclib.seeds import SeedPath

#: The ladder the spec proposes. The top rung is the full half of each perturbation, written
#: here as `None` and resolved per perturbation.
DEFAULT_LADDER: tuple[int, ...] = (25, 50, 100, 200, 400)

#: Columns of `ceiling_raw.tsv`: one row per (perturbation, replicate, rung, metric).
RAW_COLUMNS = ("target_gene", "replicate", "m", "metric", "value", "split_scheme",
               "cells_per_side", "control_cells_per_side", "n_perturbations_scored",
               "seed_path", "scorer", "scorer_version", "scorer_official")


@dataclass(frozen=True)
class LadderPlan:
    """Which rungs will be scored, how big each arena is, and what the budget removed."""

    rungs: tuple[int, ...]
    cells_per_side: Mapping[int, int]
    control_cells: int
    eligible: tuple[str, ...]
    excluded: Mapping[str, str]
    dropped_rungs: Mapping[int, str]
    top_rung_cap: str = ""

    def as_dict(self) -> dict[str, object]:
        return {"rungs": list(self.rungs),
                "cells_per_side": {str(k): v for k, v in sorted(self.cells_per_side.items())},
                "control_cells_per_side": self.control_cells,
                "n_eligible": len(self.eligible), "eligible": list(self.eligible),
                "excluded": dict(sorted(self.excluded.items())),
                "dropped_rungs": {str(k): v for k, v in sorted(self.dropped_rungs.items())},
                "top_rung_cap": self.top_rung_cap}


def plan(index: CellIndex, min_cells: int, requested: Sequence[int] = DEFAULT_LADDER,
         control_cells: int = 0, max_cells_per_side: int | None = None) -> LadderPlan:
    """Decide the ladder for this dataset and this machine.

    A perturbation enters the arena when it has at least `min_cells` cells. The ladder's top
    rung is the largest half any eligible perturbation has — at that rung every perturbation
    contributes its whole half, which is the measurement the half-size correction starts from.

    `max_cells_per_side` is the measured memory budget. A requested rung above it is dropped,
    but the *top* rung is **capped** rather than dropped: it is reduced to the largest per-side
    count that fits, so the ladder keeps a near-full-half measurement for every perturbation
    whose half is below the cap instead of losing the high end altogether. The cap is recorded,
    because a capped top rung means the Spearman-Brown cross-check compares against the largest
    measured rung rather than against exactly `n_p / 2`.

    `control_cells` of 0 means the whole control half, which is what a real submission is scored
    against.
    """
    counts = index.counts()
    eligible, excluded = [], {}
    for name in index.perturbations:
        if name == index.control_label:
            continue
        if counts[name] < min_cells:
            excluded[name] = f"{counts[name]} cells, below the minimum of {min_cells}"
        else:
            eligible.append(name)
    halves = {name: counts[name] // 2 for name in eligible}
    control_half = counts[index.control_label] // 2
    per_side_control = control_half if control_cells <= 0 else min(control_cells, control_half)
    top = max(halves.values()) if halves else 0
    cap_note = ""
    if top and max_cells_per_side is not None:
        fitted = _largest_fitting_rung(halves, per_side_control, max_cells_per_side, top)
        if fitted < top:
            cap_note = (f"the top rung is the full half of every perturbation, {top} cells for "
                        f"the largest, which needs "
                        f"{_side_size(halves, per_side_control, top)} cells per side and "
                        f"exceeds the budget of {max_cells_per_side}; it is capped at "
                        f"{fitted}. Perturbations with a half at or below {fitted} still "
                        "contribute their whole half at the top rung; the rest are truncated, "
                        "so the Spearman-Brown cross-check compares against the largest "
                        "measured rung and not against exactly n_p / 2.")
            top = fitted
    rungs = sorted({int(m) for m in requested if 0 < int(m) < top} | ({top} if top else set()))
    sizes, dropped = {}, {}
    for m in rungs:
        size = _side_size(halves, per_side_control, m)
        if max_cells_per_side is not None and size > max_cells_per_side:
            dropped[m] = (f"{size} cells per side exceeds the budget of "
                          f"{max_cells_per_side}")
        else:
            sizes[m] = size
    return LadderPlan(rungs=tuple(sorted(sizes)), cells_per_side=sizes,
                      control_cells=per_side_control, eligible=tuple(eligible),
                      excluded=excluded, dropped_rungs=dropped, top_rung_cap=cap_note)


def _side_size(halves: Mapping[str, int], control_cells: int, m: int) -> int:
    """Cells on one side of the arena at rung `m`."""
    return sum(min(m, half) for half in halves.values()) + control_cells


def _largest_fitting_rung(halves: Mapping[str, int], control_cells: int, budget: int,
                          top: int) -> int:
    """The largest rung whose arena fits in `budget`, by bisection on the rung.

    The side size is non-decreasing in the rung, so bisection finds the boundary exactly.
    """
    if _side_size(halves, control_cells, top) <= budget:
        return top
    low, high = 1, top
    while low < high:
        middle = (low + high + 1) // 2
        if _side_size(halves, control_cells, middle) <= budget:
            low = middle
        else:
            high = middle - 1
    return low


@dataclass(frozen=True)
class ReplicateSplit:
    """One replicate's halves, for every eligible perturbation and for the control pool."""

    replicate: int
    halves: Mapping[str, splits.Halves]
    control: splits.Halves
    control_label: str
    scheme: str

    def selections(self, m: int, seed_path: SeedPath,
                   control_cells: int) -> tuple[arena.Selection, arena.Selection]:
        """The A and B selections at rung `m`, each with its own control half.

        The control half is subsampled with a seed path that does *not* depend on `m`, so every
        rung of a replicate is referenced against the same control cells and the ladder varies
        only the quantity the extrapolation is about: the perturbation's own cells.
        """
        a_selection: dict[str, np.ndarray] = {}
        b_selection: dict[str, np.ndarray] = {}
        for name, half in self.halves.items():
            subsets = splits.nested_subsets(half, [min(m, half.size)],
                                            seed_path.then(pert=name, part="ladder"))
            for size, (a, b) in subsets.items():
                if size > 0:
                    a_selection[name], b_selection[name] = a, b
        control_sets = splits.nested_subsets(
            self.control, [control_cells if control_cells > 0 else self.control.size],
            seed_path.then(part="control"))
        (control_a, control_b), = control_sets.values()
        a_selection[self.control_label] = control_a
        b_selection[self.control_label] = control_b
        return a_selection, b_selection


def split_replicate(index: CellIndex, replicate: int, eligible: Sequence[str],
                    seed_path: SeedPath, scheme: str = "cells") -> ReplicateSplit:
    """Split every eligible perturbation and the control pool for one replicate.

    `scheme` is "cells" for the stratified cell split, or "guides" for the guide split that
    estimates the reagent-heterogeneity component. A perturbation with one guide cannot be
    guide-split and is absent from a guide-split replicate, which the caller records.
    """
    halves: dict[str, splits.Halves] = {}
    for name in eligible:
        positions = index.positions(name)
        path = seed_path.then(pert=name)
        if scheme == "guides":
            split = splits.guide_halves(positions, index.guide.of(positions), path)
            if split is not None:
                halves[name] = split
            continue
        halves[name] = splits.stratified_halves(
            positions, index.guide.of(positions), index.batch.of(positions),
            index.total_umi[positions], path)
    control_positions = index.positions(index.control_label)
    control = splits.stratified_halves(
        control_positions, index.guide.of(control_positions),
        index.batch.of(control_positions), index.total_umi[control_positions],
        seed_path.then(pert=index.control_label))
    return ReplicateSplit(replicate=replicate, halves=halves, control=control,
                          control_label=index.control_label, scheme=scheme)


def score_rung(scorer: Scorer, source: str | Path, index: CellIndex, split: ReplicateSplit,
               m: int, control_cells: int, sorted_source: bool,
               seed_path: SeedPath) -> tuple[ScoreTable, int]:
    """Score one rung of one replicate; (the table, the cells per side)."""
    a_selection, b_selection = split.selections(m, seed_path, control_cells)
    call = seed_path.text
    table = arena.score_selection(scorer, source, index, a_selection, b_selection,
                                  sorted_source, call)
    return table, arena.selection_size(a_selection)


def raw_rows(table: ScoreTable, replicate: int, m: int, scheme: str, cells_per_side: int,
             control_cells: int, seed_path: SeedPath) -> list[dict[str, object]]:
    """One row per (perturbation, metric) of a scored rung, carrying its seed path."""
    provenance = table.provenance()
    return [{"target_gene": name, "replicate": replicate, "m": m, "metric": key,
             "value": table.value(key, name), "split_scheme": scheme,
             "cells_per_side": cells_per_side, "control_cells_per_side": control_cells,
             "n_perturbations_scored": len(table.perturbations),
             "seed_path": seed_path.then(metric=key, pert=name).text, **provenance}
            for key in METRIC_KEYS for name in table.perturbations]
