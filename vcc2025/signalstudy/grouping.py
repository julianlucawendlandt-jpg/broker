"""Layer 2: a candidate's grouping, its support and its gain.

Everything in this module takes the artifact as the source of truth. `values_of` is the
orchestrator's own `learned.score_artifact`; `labels_of` turns its values into the integer labels
`objectives.cross_rep_gain` wants, mapping a unit the artifact cannot score to -1, which the
objective drops. A module that computed its grouping any other way could be ranked on one
quantity and screened on another, so no other way is offered here.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence

import numpy as np
from data.adapters.utils.learned import ALPHABET, score_artifact
from data.discovery import patterns
from data.discovery.objectives import PSEUDOCOUNT, GainResult, cross_rep_gain

#: The label of a unit the artifact cannot score (its window is shorter than the pattern).
#: `cross_rep_gain` leaves such a unit out of both the model and the baseline.
DROPPED = -1


def values_of(artifact: Mapping[str, object], sequences: Sequence[str],
              alphabet: str = ALPHABET) -> np.ndarray:
    """The artifact's value for every unit, exactly as the orchestrator's `screen` computes
    it."""
    return score_artifact(dict(artifact), sequences, alphabet)


def labels_of(values: np.ndarray) -> np.ndarray:
    """The integer grouping of the artifact's values, NaN becoming `DROPPED`."""
    x = np.asarray(values, dtype=np.float64)
    out = np.where(np.isnan(x), DROPPED, x)
    if not np.allclose(out[out != DROPPED], np.round(out[out != DROPPED])):
        raise ValueError("an artifact produced a non-integer value; a grouping needs a label "
                         "per unit, so only count and presence modes may be used")
    return np.round(out).astype(np.int64)


def labels_for(artifact: Mapping[str, object], sequences: Sequence[str],
               alphabet: str = ALPHABET) -> np.ndarray:
    """The grouping an artifact defines over the units described by `sequences`."""
    return labels_of(values_of(artifact, sequences, alphabet))


def group_sizes(labels: np.ndarray) -> dict[int, int]:
    """How many units each label holds, the dropped ones left out."""
    x = np.asarray(labels, dtype=np.int64)
    return {int(v): int((x == v).sum()) for v in np.unique(x) if v != DROPPED}


def supported(labels: np.ndarray, min_support: int) -> bool:
    """Whether every group holds at least `min_support` units, and there are at least two.

    Enforced at candidate construction, as the specification requires: a group below the
    minimum is not estimable, so the gain it earns is noise rather than a small true effect, and
    filtering after scoring would mean selecting on the score.
    """
    sizes = group_sizes(labels)
    return len(sizes) >= 2 and min(sizes.values()) >= min_support


def gain(counts: np.ndarray, labels: np.ndarray, *,
         baseline: np.ndarray | None = None,
         pseudocount: float = PSEUDOCOUNT) -> GainResult:
    """The cross-replicate gain per read of this grouping over the pooled baseline.

    A thin, deliberate wrapper: it exists so that every score in this study goes through one
    call of the framework's objective with the same pseudocount, and so that the unit axis of
    `counts` is asserted against the labels rather than broadcast by accident.
    """
    counts = np.asarray(counts)
    labels = np.asarray(labels, dtype=np.int64)
    if counts.ndim != 3 or counts.shape[1] != len(labels):
        raise ValueError(f"counts {counts.shape} does not hold one row per label "
                         f"({len(labels)})")
    return cross_rep_gain(counts, labels, baseline_groups=baseline, pseudocount=pseudocount)


def describe(sizes: Mapping[int, int]) -> str:
    """Group sizes as the report writes them: `0:36|1:36|2:36|3:37`."""
    return "|".join(f"{label}:{size}" for label, size in sorted(sizes.items()))


#: Candidates scored in one batched call. The intermediate is
#: (2 parts, chunk, 2 groups, n_bins) float64, which at 18k genes is about 74 MB per 128
#: candidates; the objective's own broadcasting needs a few multiples of that.
BATCH = 128


def batch_gain(counts: np.ndarray, indicators: np.ndarray, chunk: int = BATCH) -> np.ndarray:
    """The gain per read of many *binary* groupings at once, one per row of `indicators`.

    The search families propose hundreds of binary partitions per call and scoring them one at a
    time dominates the run, so they are scored the way the framework's own pattern modules score
    k-mers: the per-group read sums are formed with one matrix product and handed to
    `objectives.group_gain`, whose batch axis evaluates every candidate in one pass. The result
    is the same number `gain` returns for each row, to rounding; `tests/test_grouping.py` pins
    that.
    """
    counts = np.asarray(counts, dtype=np.float64)
    rows = np.asarray(indicators, dtype=np.float64)
    if rows.ndim != 2 or rows.shape[1] != counts.shape[1]:
        raise ValueError(f"indicators {rows.shape} does not hold one column per unit "
                         f"({counts.shape[1]})")
    totals = counts.sum(axis=1)                               # (parts, bins)
    out = np.empty(len(rows))
    for start in range(0, len(rows), max(int(chunk), 1)):
        block = rows[start:start + max(int(chunk), 1)]
        inside = np.stack([block @ part for part in counts])   # (parts, chunk, bins)
        cells = np.stack([totals[:, None, :] - inside, inside], axis=2)
        out[start:start + len(block)] = patterns.scores(cells, np.arange(2),
                                                        np.zeros(2, dtype=np.int64))
    return out
