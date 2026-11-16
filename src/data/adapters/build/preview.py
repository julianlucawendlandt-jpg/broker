"""`preview_feature`: one feature of a draft on its fixture, as the builder shows it (section 8).

The fixture is built in full first (so a preview never shows a feature of a draft that does
not build), then the feature's values are computed again for the first units, as the hook
returned them.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from ... import assemble
from ...contracts import UnitRecord
from ..utils import spec as s
from ..utils.errors import SpecError
from .validate import AdapterWarning, build_fixture, load_draft, warnings_of

MAX_PREVIEW_UNITS = 200


@dataclass(frozen=True)
class PreviewUnit:
    id: str
    fields: Mapping[str, Any]       # the unit fields the hooks see
    value: Any                      # as the hook returned it (checked)


@dataclass(frozen=True)
class FeaturePreviewResult:
    feature: str
    role: str
    kind: str                       # the core Feature kind; CATEGORICAL for a stratum
    n_columns: int
    units: tuple[PreviewUnit, ...]
    distribution: Mapping[str, Any]  # n_units, n_missing, then levels_used or mean and sd
    warnings: tuple[AdapterWarning, ...]


def _distribution(decl: s.FeatureDecl, values: Sequence[Any]) -> dict[str, Any]:
    """Over all kept units: n_units; n_missing, the units without any code (-1 everywhere) or,
    continuous, without a value (NaN, a learned feature's excluded units); levels_used, the
    distinct codes (flags: the distinct values), or mean and sd of the values present for a
    continuous feature."""
    out: dict[str, Any] = {"n_units": len(values), "n_missing": 0}
    if isinstance(decl.encode, s.Continuous):
        arrays = [np.asarray(v, dtype=np.float64).reshape(-1) for v in values]
        out["n_missing"] = sum(1 for a in arrays if len(a) and np.isnan(a).all())
        x = np.concatenate(arrays) if arrays else np.zeros(0)
        x = x[~np.isnan(x)]
        out.update(mean=float(x.mean()) if len(x) else None,
                   sd=float(x.std()) if len(x) else None)
        return out
    if isinstance(decl.encode, s.Flag):
        out["levels_used"] = len({bool(x) for v in values for x in np.asarray(v).reshape(-1)})
        return out
    codes = [np.asarray(v, dtype=np.int64).reshape(-1) for v in values]
    out["n_missing"] = sum(1 for c in codes if not (c >= 0).any())
    out["levels_used"] = len({int(x) for c in codes for x in c if x >= 0})
    return out


def _plain(value: Any) -> Any:
    """A value as plain data (arrays as lists)."""
    return value.tolist() if isinstance(value, np.ndarray) else value


def preview_feature(draft_dir: str, feature: str, n_units: int, *,
                    reserved: Sequence[str] = ()) -> FeaturePreviewResult:
    """The feature's values for the first n_units kept units of the fixture (1 .. 200), its
    distribution over all of them and its warnings. SpecError for an unknown feature or one
    not built with the fixture's params; the fixture build's own error if it fails."""
    if not 1 <= n_units <= MAX_PREVIEW_UNITS:
        raise SpecError([f"n_units {n_units} is outside 1 .. {MAX_PREVIEW_UNITS}"])
    adapter = load_draft(draft_dir, reserved=reserved)
    if feature not in {f.name for f in adapter.spec.features}:
        raise SpecError([f"unknown feature {feature!r}; features: "
                         + ", ".join(f.name for f in adapter.spec.features)])
    decl = adapter.spec.feature(feature)
    m, build = build_fixture(adapter)
    ds = build.dataset
    params = assemble.resolve_params(adapter.param_defaults, m.params)
    raw = adapter.read(m, params)
    records = [UnitRecord(id=u.id, group=u.group, length=u.length, anchor=u.anchor,
                          meta=raw.units[u.id]) for u in ds.units]
    values = adapter.feature_values(records, params, feature)
    if values is None:
        raise SpecError([f"feature {feature!r} is not built with the fixture's params "
                         f"(when: {s.to_data(decl.when)})"])
    if decl.role == "stratum":
        kind = "CATEGORICAL"
        n_columns = int(max((int(np.max(v, initial=-1)) for v in ds.strata[feature]),
                            default=-1)) + 1
    else:
        built = ds.feature(feature)
        kind, n_columns = built.kind, built.n_columns
    units = tuple(PreviewUnit(id=r.id, fields=dict(r.meta), value=_plain(v))
                  for r, v in zip(records[:n_units], values[:n_units], strict=True))
    warnings = tuple(w for w in warnings_of(adapter.spec, build, adapter.analysis_defaults)
                     if w.feature == feature)
    return FeaturePreviewResult(feature=feature, role=decl.role, kind=kind,
                                n_columns=n_columns, units=units,
                                distribution=_distribution(decl, values), warnings=warnings)
