"""Layer 7: `signal.tsv`, the one derived table.

The run folder is written by `run_discovery` and is not reimplemented here. This module adds the
table a person reads: one row per candidate the run saw, kept or dropped, with its gain, its
null-free provenance and its status, and nothing silently left out.

Two things it does beyond reformatting:

* **It recomputes every kept candidate's gain from the artifact alone**, over exactly the units
  `units.u64` says the run consumed, and compares the result with the score the run recorded.
  That is the study's parity check. A mismatch means either the artifact does not reproduce the
  grouping it was scored on or the counts tensor has changed under the run, and both make the
  whole table meaningless, so `ParityError` stops the report rather than annotating it.
* **It names what the gain is not.** `cross_replicate` is taken from the objective rather than
  assumed; `scale_reference` marks the candidate that is nearly the outcome; `not_out_of_sample`
  marks the factorisation family, whose groupings are read off one of the two replicates the
  gain also scores.
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from data.adapters.utils.discovery import Limits, call
from data.adapters.utils.unitset import read_units, unit_ids64
from data.discovery_runs import data_of, order_units, prefix_size

from vcclib.tables import write_table

from . import attributes as pre
from . import grouping
from .encoding import Layout
from .errors import ParityError
from .module import DISC_PREFIX, HAND_PREFIX
from .tensor import CountsTensor

#: The columns of `signal.tsv`, in the order they are written.
SIGNAL_COLUMNS = (
    "rank", "origin", "family", "key", "label", "how_built", "n_groups", "group_sizes",
    "gain_per_read", "n_reads_scored", "cross_replicate", "n_units_scored", "support",
    "strength", "status", "first_step", "strength_by_step",
    "null_median", "null_p95", "null_max", "null_b", "gain_over_null",
    "drop_reason", "redundant_of",
    "score_recorded", "parity_abs_error", "scale_reference", "not_out_of_sample",
)

#: How far a recomputed gain may sit from the recorded score. The two are the same arithmetic on
#: the same inputs, so the only difference admitted is the order floating-point addition happened
#: in: the module scores a batch of candidates at once and the report scores them one at a time.
PARITY_TOLERANCE = 1e-9

#: How many size-preserving permutations stand in for a candidate's null by default.
NULL_PERMUTATIONS = 50

#: Where the screened-out candidates start in the ranked table; they have no rank of their own.
DROPPED_RANK = 90_000

#: The family whose groupings are not fully out of sample (see `generators.factorisation`).
NOT_OUT_OF_SAMPLE = ("factor",)


def replay_details(loaded: Any, module: Any, request: Any, run: Run) -> dict[str, str]:
    """Re-derive how each candidate was built, by repeating the run's final `extract` call.

    `Candidate` has no field for a rule text and the run folder is written by the orchestrator,
    so the texts exist only in the module instance that produced them. A reused run never calls
    the module, and an earlier version of this report filled the column with a placeholder — which
    meant re-running the pipeline silently produced a worse table than the first run had.

    Replaying is exact rather than approximate. The orchestrator consumes units in the order
    `order_units` gives for the scheme seed, takes the first `prefix_size(fraction, n)` of them
    at a step, and calls the module with `default_rng([seed, 2, step])`. All four are recorded in
    `run.json`, so the final step's call can be repeated and its rule texts recovered. It costs
    one module call and makes `signal.tsv` a function of the run folder, the tensor and the
    layout, with nothing held in memory from an earlier process.
    """
    scheme = run.run["scheme"]                                   # type: ignore[index]
    step = int(run.run["steps"][-1]["index"])                    # type: ignore[index]
    fraction = float(run.run["steps"][-1]["fraction"])           # type: ignore[index]
    full, _ = data_of(loaded, str(run.run["sequence_field"]))    # type: ignore[index]
    order = order_units(unit_ids64(full.unit_keys.tolist()), int(scheme["seed"]))
    prefix = full.take(order[:prefix_size(fraction, len(full.unit_keys))])
    limits = Limits(float(request.max_seconds_per_call), int(request.max_candidates))
    call(module, prefix, dict(run.run["params"]),                # type: ignore[index]
         np.random.default_rng([int(scheme["seed"]), 2, step]), limits)
    return dict(module.details)


@dataclass(frozen=True)
class Run:
    """A finished run folder, read back."""

    run_id: str
    run: Mapping[str, object]
    candidates: Mapping[str, object]
    unit_keys: tuple[str, ...]

    @property
    def rows(self) -> Sequence[Mapping[str, object]]:
        return list(self.candidates["candidates"])            # type: ignore[index]

    @property
    def dropped(self) -> Sequence[Mapping[str, object]]:
        return list(self.candidates["dropped"])               # type: ignore[index]

    @property
    def diagnostics(self) -> Mapping[str, object]:
        return dict(self.candidates["diagnostics"])           # type: ignore[arg-type]


def read_run(folder: str | Path, unit_keys: Sequence[str]) -> Run:
    """The run folder, with the consumed units resolved back to their keys.

    `units.u64` holds 64-bit hashes of the unit ids, sorted, so the keys are recovered by hashing
    the dataset's keys and testing membership rather than by inverting the hash.
    """
    folder = Path(folder)
    run = json.loads((folder / "run.json").read_text(encoding="utf-8"))
    candidates = json.loads((folder / "candidates.json").read_text(encoding="utf-8"))
    consumed = read_units(str(folder / "units.u64"))
    keys = [str(k) for k in unit_keys]
    taken = consumed.contains(unit_ids64(keys))
    found = tuple(key for key, inside in zip(keys, taken, strict=True) if inside)
    if len(found) != len(consumed):
        raise ParityError(f"{folder.name}: {len(consumed)} units were consumed but "
                          f"{len(found)} of the dataset's keys hash into that set")
    return Run(run_id=str(run["run_id"]), run=run, candidates=candidates, unit_keys=found)


def build(run: Run, tensor: CountsTensor, layout: Layout,
          details: Mapping[str, str] | None = None, *, null_b: int = NULL_PERMUTATIONS,
          seed: int = 0) -> list[dict[str, object]]:
    """The rows of `signal.tsv`: the kept candidates recomputed, then the dropped ones."""
    details = dict(details or {})
    at = {key: j for j, key in enumerate(tensor.unit_keys)}
    rows_of_run = [at[key] for key in run.unit_keys]
    counts = tensor.counts[:, rows_of_run, :]
    sequences = tuple(layout.sequences[j] for j in rows_of_run)
    out = [{"rank": _rank(j + 1),
            **_kept(row, counts, sequences, layout, details, b=null_b, seed=seed)}
           for j, row in enumerate(run.rows)]
    out += [{"rank": _rank(DROPPED_RANK + j), **_dropped(row, details)}
            for j, row in enumerate(run.dropped)]
    return out


def _rank(position: int) -> str:
    """The rank as zero-padded text, because the table is sorted on its rendered columns and
    "10" sorts before "7"."""
    return f"{position:05d}"


def _null(counts: np.ndarray, labels: np.ndarray, b: int, seed: int) -> dict[str, object]:
    """What an arbitrary grouping of the same shape earns, as a reference for `gain_per_read`.

    The pooled baseline makes a gain of zero the model-level null, but it does not say what a
    *meaningless* grouping of these units scores, and that is not zero. Two replicate halves of
    one perturbation hold nearly the same profile, so any partition of the units separates real
    differences between them and earns a positive gain: in testing, a grouping built to be
    independent of a planted signal still reached a seventh of the planted one's score. Without
    this column a reader would take every positive number in the table for signal.

    The permutation keeps the group sizes and shuffles which unit sits in which group, so it asks
    the one question that matters: does *this* assignment of units to groups beat an arbitrary
    assignment of the same shape? `-1` stays where it is, since a dropped unit is dropped by the
    candidate's own construction rather than by the grouping it induces.
    """
    if b <= 0:
        return {"null_median": "", "null_p95": "", "null_max": "", "null_b": 0,
                "gain_over_null": ""}
    rng = np.random.default_rng([seed, 7, len(labels)])
    movable = np.flatnonzero(labels != grouping.DROPPED)
    draws = np.empty(b)
    shuffled = labels.copy()
    for j in range(b):
        shuffled[movable] = rng.permutation(labels[movable])
        draws[j] = grouping.gain(counts, shuffled).gain_per_read
    return {"null_median": float(np.median(draws)), "null_p95": float(np.quantile(draws, 0.95)),
            "null_max": float(draws.max()), "null_b": b, "gain_over_null": ""}


def _kept(row: Mapping[str, object], counts: np.ndarray, sequences: Sequence[str],
          layout: Layout, details: Mapping[str, str], *, b: int = NULL_PERMUTATIONS,
          seed: int = 0) -> dict[str, object]:
    key = str(row["key"])
    artifact = dict(row["artifact"])                          # type: ignore[arg-type]
    labels = grouping.labels_for(artifact, sequences, layout.alphabet)
    result = grouping.gain(counts, labels)
    recorded = float(row["score"])
    error = abs(result.gain_per_read - recorded)
    if not np.isfinite(error) or error > PARITY_TOLERANCE:
        raise ParityError(
            f"{key}: the run recorded {recorded!r} but recomputing the grouping from its own "
            f"artifact over the {len(sequences)} consumed units gives "
            f"{result.gain_per_read!r}")
    sizes = grouping.group_sizes(labels)
    null = _null(counts, labels, b, seed)
    if null["null_b"]:
        median = float(null["null_median"])                   # type: ignore[arg-type]
        null["gain_over_null"] = (result.gain_per_read / median if median > 0 else "")
    return {**_common(key, row, details, len(sequences)), **null,
            "label": str(row["label"]),
            "n_groups": len(sizes), "group_sizes": grouping.describe(sizes),
            "gain_per_read": result.gain_per_read,
            "n_reads_scored": result.n_reads_scored,
            "cross_replicate": result.cross_replicate,
            "support": int(row["support"]),
            "strength": float(row["strength"]),
            "status": str(row["status"]),
            "first_step": int(row["first_step"]),
            "strength_by_step": "|".join("NA" if v is None else f"{float(v):.4g}"
                                         for v in row["strength_by_step"]),  # type: ignore
            "drop_reason": "", "redundant_of": "",
            "score_recorded": recorded, "parity_abs_error": error}


def _dropped(row: Mapping[str, object], details: Mapping[str, str]) -> dict[str, object]:
    """A screened-out candidate. The run records no artifact for one, so its grouping cannot be
    recomputed; its recorded score is carried and the gain column is left empty rather than
    filled with a number of unknown provenance."""
    key = str(row["key"])
    return {**_common(key, row, details, 0),
            "label": str(row["label"]),
            "n_groups": "", "group_sizes": "",
            "gain_per_read": "", "n_reads_scored": "", "cross_replicate": "",
            "null_median": "", "null_p95": "", "null_max": "", "null_b": "",
            "gain_over_null": "",
            "n_units_scored": "",
            "support": int(row["support"]),
            "strength": "", "status": "DROPPED", "first_step": "", "strength_by_step": "",
            "drop_reason": str(row["drop_reason"]),
            "redundant_of": "" if row.get("of") is None else str(row["of"]),
            "score_recorded": float(row["score"]), "parity_abs_error": ""}


def _common(key: str, row: Mapping[str, object], details: Mapping[str, str],
            n_units: int) -> dict[str, object]:
    family = _family(key)
    return {"origin": "hand" if key.startswith(HAND_PREFIX) else "disc", "family": family,
            "key": key, "how_built": details.get(key, _fallback(key, row)),
            "n_units_scored": n_units,
            "scale_reference": _scale_reference(key),
            "not_out_of_sample": family in NOT_OUT_OF_SAMPLE}


def _family(key: str) -> str:
    if key.startswith(HAND_PREFIX):
        return "pre_registered"
    parts = key.split(":")
    return parts[1] if key.startswith(DISC_PREFIX) and len(parts) > 2 else "unknown"


def _scale_reference(key: str) -> bool:
    if not key.startswith(HAND_PREFIX):
        return False
    name = key[len(HAND_PREFIX):]
    return any(a.name == name and a.scale_reference for a in pre.ATTRIBUTES)


def _fallback(key: str, row: Mapping[str, object]) -> str:
    """Only reached if a candidate of the final step is absent from the replayed call, which
    would mean the replay and the run disagree about what the module returns."""
    return f"rule text not recovered; {_family(key)} candidate, label {row.get('label')!r}"


def write(path: str | Path, rows: Sequence[Mapping[str, object]]) -> Path:
    """`signal.tsv`, in the run's own ranked order.

    The writer sorts to make the file a deterministic function of its rows, so the ranking has to
    be a column rather than the order the rows arrive in: `rank` carries `final_order`'s position
    (STRONG first, then strength descending, then score descending), and the screened-out
    candidates follow it from `DROPPED_RANK`.
    """
    return write_table(path, SIGNAL_COLUMNS, rows, sort_by=("rank", "key"))
