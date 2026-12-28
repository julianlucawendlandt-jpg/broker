"""The mismatched-pair null: what a ceiling looks like when the truth belongs to someone else.

The observed split-half agreement is only interpretable against a null, and the null has to be
*matched*. Scoring `A_p` against the truth of an arbitrary other perturbation mostly measures
differences in cell count, so each perturbation is paired with one drawn from the same
cell-count decile and median-depth decile. Matching is what makes the null informative.

One draw costs one arena call, not one per perturbation. The whole truth side is relabelled at
once by a derangement within strata — `pairing[p]` is the perturbation whose truth cells are
presented under the name `p` — so a single scorer call gives every perturbation one mismatched
pair simultaneously, and 200 calls give the 200 pairs each perturbation needs. A derangement
also guarantees no perturbation is ever paired with itself, and a bijection guarantees no truth
appears twice, which would let the discrimination metric compare a truth with itself.

A stratum with a single member cannot be deranged. Those perturbations are recorded as having
no null rather than being paired across strata, which would reintroduce the very mismatch the
stratification removes.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from vcclib import arena
from vcclib.index import CellIndex
from vcclib.scorer import METRIC_KEYS, Scorer, ScoreTable
from vcclib.seeds import SeedPath
from vcclib.stats import decile_bins, matched_strata

from . import ladder

#: Columns of `ceiling_null.tsv`: one row per (perturbation, draw, metric).
NULL_COLUMNS = ("target_gene", "draw", "m", "metric", "value", "paired_with", "stratum",
                "cells_per_side", "seed_path", "scorer", "scorer_version", "scorer_official")

#: Quantile bins per matching variable. Deciles, as the spec sets them.
MATCH_BINS = 10


@dataclass(frozen=True)
class Matching:
    """Which perturbations count as comparable for the purposes of the null."""

    stratum_of: Mapping[str, int]
    sizes: Mapping[int, int]
    unmatched: tuple[str, ...]
    merged_strata: int = 0

    def as_dict(self) -> dict[str, object]:
        return {"n_strata": len(self.sizes),
                "stratum_sizes": {str(k): v for k, v in sorted(self.sizes.items())},
                "unmatched": list(self.unmatched),
                "merged_singleton_strata": self.merged_strata,
                "merge_note": (f"{self.merged_strata} perturbations were alone in their "
                               "stratum and were folded into the nearest occupied one. Their "
                               "null is matched less closely on cell count and depth than the "
                               "rest; dropping them instead would have removed the largest "
                               "and smallest perturbations, which are the tails the analysis "
                               "is about." if self.merged_strata else ""),
                "stratum_of": dict(sorted(self.stratum_of.items()))}


def matching(index: CellIndex, eligible: Sequence[str],
             n_bins: int = MATCH_BINS) -> Matching:
    """Group the eligible perturbations by cell-count decile and median-depth decile.

    Strata left holding a single perturbation are folded into their nearest neighbour, because
    a perturbation that cannot be paired has no null and so can never be declared measurable.
    """
    names = list(eligible)
    counts = np.array([len(index.positions(n)) for n in names], dtype=np.float64)
    depths = np.array([index.median_depth(n) for n in names], dtype=np.float64)
    count_bin = decile_bins(counts, n_bins)
    depth_bin = decile_bins(depths, n_bins)
    strata, _ = matched_strata(count_bin, depth_bin)
    strata, merged = _merge_singletons(strata, count_bin, depth_bin)
    stratum_of = {name: int(s) for name, s in zip(names, strata, strict=True)}
    sizes: dict[int, int] = {}
    for stratum in stratum_of.values():
        sizes[stratum] = sizes.get(stratum, 0) + 1
    unmatched = tuple(sorted(n for n, s in stratum_of.items() if sizes[s] < 2))
    return Matching(stratum_of=stratum_of, sizes=sizes, unmatched=unmatched,
                    merged_strata=merged)


def _merge_singletons(strata: np.ndarray, count_bin: np.ndarray,
                      depth_bin: np.ndarray) -> tuple[np.ndarray, int]:
    """Fold every stratum of one member into its nearest neighbouring stratum.

    A perturbation alone in its stratum can never be paired, however many draws are taken, so
    it would have no null at all and could never be declared measurable. The smoke run showed
    this is not hypothetical: 35 of 145 perturbations were alone in the cross of cell-count
    decile and depth decile, and 105 of the 435 summary rows had no null.

    Dropping those perturbations would quietly remove the most unusual ones — the largest and
    the smallest, exactly the tails the analysis is about. Instead the stratum is widened: a
    singleton joins the occupied stratum nearest it in (cell-count bin, depth bin), by
    Manhattan distance on the bins. That weakens the match for those perturbations, which is
    why the count is recorded and reported with the null rather than left implicit.
    """
    strata = np.array(strata, dtype=np.int64, copy=True)
    sizes: dict[int, int] = {}
    for stratum in strata.tolist():
        sizes[stratum] = sizes.get(stratum, 0) + 1
    singletons = [s for s, n in sizes.items() if n == 1]
    if not singletons:
        return strata, 0
    # A stratum's position is the bin pair its members share.
    position = {int(s): (int(count_bin[strata == s][0]), int(depth_bin[strata == s][0]))
                for s in sizes}
    merged = 0
    for lonely in sorted(singletons):
        if sizes.get(lonely, 0) != 1:
            continue  # already absorbed another singleton
        here = position[lonely]
        candidates = [(abs(position[s][0] - here[0]) + abs(position[s][1] - here[1]), s)
                      for s, n in sizes.items() if s != lonely and n >= 1]
        if not candidates:
            continue
        _distance, target = min(candidates)
        strata[strata == lonely] = target
        sizes[target] = sizes.get(target, 0) + sizes.pop(lonely)
        merged += 1
    return strata, merged


def score_draw(scorer: Scorer, source: str | Path, index: CellIndex, match: Matching, m: int,
               control_cells: int, sorted_source: bool,
               seed_path: SeedPath) -> tuple[ScoreTable, dict[str, str], int]:
    """One null draw: split afresh, relabel the truth side by a derangement, score it once.

    The split is drawn again for each draw rather than reusing a headline replicate's, so the
    null carries the same split-to-split variability as the observed values it is compared
    with. Returns the table, the pairing it used, and the cells per side.
    """
    split = ladder.split_replicate(index, replicate=-1, eligible=tuple(match.stratum_of),
                                   seed_path=seed_path.then(part="split"))
    a_selection, b_selection = split.selections(m, seed_path.then(part="ladder"),
                                                control_cells)
    pairing = arena.draw_pairing(sorted(split.halves), match.stratum_of, index.control_label,
                                seed_path.then(part="pairing").generator())
    pairing[index.control_label] = index.control_label
    keep = {p: a_selection[p] for p in pairing if p in a_selection}
    relabelled = arena.mismatched(b_selection, pairing, index.control_label)
    pred = arena.build_side(source, index, keep, sorted_source)
    real = arena.build_side(source, index, relabelled, sorted_source)
    table = arena.score_pair(scorer, pred, real, seed_path.text)
    return table, pairing, arena.selection_size(keep)


def null_rows(table: ScoreTable, pairing: Mapping[str, str], match: Matching, draw: int,
              m: int, cells_per_side: int, seed_path: SeedPath) -> list[dict[str, object]]:
    """One row per (perturbation, metric) of a null draw."""
    provenance = table.provenance()
    return [{"target_gene": name, "draw": draw, "m": m, "metric": key,
             "value": table.value(key, name), "paired_with": pairing.get(name, ""),
             "stratum": match.stratum_of.get(name, -1), "cells_per_side": cells_per_side,
             "seed_path": seed_path.then(metric=key, pert=name).text, **provenance}
            for key in METRIC_KEYS for name in table.perturbations]
