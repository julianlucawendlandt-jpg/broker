"""The feature table as unit-level attributes, for the existing subgroup conjunction search.

The pair study and the unit-level study ask different questions of the same table. A pair relation
is a function of two rows; a unit-level attribute is one row's value, scored by grouping the 292
knockouts on it and asking whether the groups have different response profiles. Both are worth
asking, and the same columns serve both.

`merge` turns the table into `Inputs.values` and `Inputs.declared`, so the whole existing
machinery - quantile binning, rare-level collapsing, the subgroup conjunction search, the
stratified comparison - runs over the new columns with nothing rewritten. It is reached through
`--extra-features` on `signalstudy.run`, which defaults to off: a run that does not pass it is
unchanged.

Expect this to stay underpowered, and the report says so. Two hundred and ninety-two units is the
hard limit, and it is the reason the pair level exists: the same table against 5.3 million
(knockout, gene) cells has four orders of magnitude more to go on.

Three columns are deliberately **not** carried over. `knockdown_efficacy`,
`cells_per_perturbation` and `median_depth` are already in the frozen pre-registered list under
those very names, and adding them again would test one hypothesis twice under two labels and
inflate the denominator of every correction.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

import numpy as np

from ..annotations import rows_of
from ..attributes import Attribute
from ..errors import SignalError
from ..inputs import Inputs

#: Carried over from the table but already in the frozen list; see the module docstring.
ALREADY_DECLARED = frozenset({"knockdown_efficacy", "cells_per_perturbation", "median_depth"})

#: Prefix on every attribute built here, so a table column can never be mistaken for one of the
#: eight pre-registered attributes in a ranked table.
PREFIX = "feature:"

#: A categorical column with more levels than this is not a grouping of 292 units - it is a name
#: for each of them. `ensembl_id`, `hgnc_id` and the nearest-neighbour columns are of that kind.
MAX_LEVELS = 40

#: Bins for a numeric column the bridge has to bin itself; see `_as_values`.
QUANTILES = 4


def read(path: str | Path) -> tuple[list[str], list[dict[str, str]]]:
    """`features.tsv` as its column order and its rows."""
    rows = list(rows_of(path, delimiter="\t"))
    if not rows:
        raise SignalError(f"{path}: no rows")
    if "gene" not in rows[0]:
        raise SignalError(f"{path}: no 'gene' column; is this a features.tsv?")
    return [c for c in rows[0] if c != "gene"], rows


def merge(found: Inputs, path: str | Path, keys: Sequence[str]) -> Inputs:
    """`found` with the table's columns added as attributes, one value per unit in `keys` order."""
    columns, rows = read(path)
    by_gene = {row["gene"]: row for row in rows}
    values = dict(found.values)
    declared = list(found.declared)
    added, skipped = 0, []
    for column in columns:
        if column in ALREADY_DECLARED:
            skipped.append(f"{column} (already in the frozen list)")
            continue
        raw = [by_gene.get(str(key), {}).get(column, "") for key in keys]
        kind = _kind(raw)
        if kind is None:
            skipped.append(f"{column} ({_why(raw)})")
            continue
        name = f"{PREFIX}{column}"
        values[name] = _as_values(raw, kind)
        if kind == "quantile" and any(v is None for v in values[name]):
            # The encoder requires a quantile attribute to be finite everywhere, and rightly: a
            # NaN has no place in a quantile. One knocked-out gene (TAZ) has no GENCODE model, so
            # dropping every column with a gap would cost almost the whole table for the sake of
            # one gene. Binning here instead keeps the grouping and makes the gap a level of its
            # own, which is the honest encoding of "we do not know this gene's exon count".
            values[name] = _binned(values[name])
            kind = "categorical"
        declared.append(Attribute(name=name, source=f"features.tsv:{column}", kind=kind,
                                  description=f"{column}, from the pair-level feature table"))
        added += 1
    note = (f"unit-level attributes from {path}: {added} added, {len(skipped)} not carried over "
            f"({'; '.join(skipped[:6])}{' ...' if len(skipped) > 6 else ''})")
    return Inputs(tensor=found.tensor, values=values, declared=tuple(declared),
                  mapping=found.mapping, notes=(*found.notes, note))


def _kind(raw: Sequence[str]) -> str | None:
    """`quantile` for a number, `categorical` for a label, None for what is not a grouping."""
    present = [v for v in raw if v != ""]
    if len(present) < MAX_LEVELS:
        return None                 # too few units hold a value to group them at all
    if ";" in "".join(present[:50]):
        return None                 # a set column: not a grouping of one unit's value
    try:
        [float(v) for v in present]
    except ValueError:
        return "categorical" if len(set(present)) <= MAX_LEVELS else None
    return "quantile" if len(set(present)) > 2 else "categorical"


def _why(raw: Sequence[str]) -> str:
    present = [v for v in raw if v != ""]
    if len(present) < MAX_LEVELS:
        return f"only {len(present)} of {len(raw)} units have a value"
    if ";" in "".join(present[:50]):
        return "a set-valued column, which is a pair relation and not a unit grouping"
    return f"{len(set(present))} distinct levels, one per unit rather than a grouping"


def _binned(values: Sequence[object], n: int = QUANTILES) -> list[object]:
    """Quantile bin labels for a numeric column, with missing as its own level.

    The bins lose their order, which the report already says of any categorical attribute, and
    the gain does not read level labels as ordered - only the redundancy filter's Spearman rho
    does. The grouping scored is the same one a quantile attribute would have produced.
    """
    numbers = np.asarray([v for v in values if v is not None], dtype=np.float64)
    if len(numbers) < n:
        return ["missing" if v is None else "q1" for v in values]
    edges = np.unique(np.quantile(numbers, np.linspace(0.0, 1.0, n + 1)[1:-1]))
    out: list[object] = []
    for value in values:
        if value is None:
            out.append("missing")
        else:
            out.append(f"q{int(np.searchsorted(edges, float(value), side='left')) + 1}")
    return out


def _as_values(raw: Sequence[str], kind: str) -> list[object]:
    if kind != "quantile":
        return [v if v else None for v in raw]
    out: list[object] = []
    for value in raw:
        try:
            out.append(float(value) if value else None)
        except ValueError:
            out.append(None)
    return out


def summary(path: str | Path, keys: Sequence[str]) -> Mapping[str, object]:
    """What `merge` would add, without building anything: for a report or a dry run."""
    columns, rows = read(path)
    by_gene = {row["gene"]: row for row in rows}
    kinds: dict[str, str] = {}
    left_out: dict[str, str] = {}
    for column in columns:
        if column in ALREADY_DECLARED:
            left_out[column] = "already in the frozen list"
            continue
        raw = [by_gene.get(str(key), {}).get(column, "") for key in keys]
        kind = _kind(raw)
        if kind is None:
            left_out[column] = _why(raw)
        else:
            kinds[column] = kind
    return {"n_units": len(keys), "added": kinds, "not_carried_over": left_out}
