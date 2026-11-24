"""Snapshot + mapping -> evalcore.types.EvalData.

- case: the mapped case field; run: the mapped run fields joined with "/";
- success: the mapped boolean field, or field == value; a record taken from the input node
  (the execution stopped before the result node) is a failure at stage EXECUTION_<STATUS>;
- version: the definition fingerprint ("fp-" + 10 hex digits), n8n's workflowVersionId (first
  8 digits) or a mapped field, in the order the versions were first run;
- slices, from each case's attributes (the latest value a record of the case carries):
    categorical  one slice per value, "field=value" (with two values only the rarer one, the
                 other is its complement)
    boolean      "field"
    above        "field>t" per threshold
    combinations "a & b": cases in every named slice
  A case without a value of some slice field is dropped; a slice with every kept case on the
  same side is dropped.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from typing import Any

import numpy as np

from evalcore.types import EvalData

from ..contracts import DataError
from .mapping import N8nMapping


def _flag(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float) and value in (0, 1):
        return bool(value)
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    return None


def _level(value: Any) -> str:
    return str(value).lower() if isinstance(value, bool) else str(value)


def version_label(record: Mapping[str, Any], mapping: N8nMapping) -> str:
    if mapping.version_mode == "field":
        value = record["values"].get(mapping.version_field)
        return "UNKNOWN" if value is None else str(value)
    if mapping.version_mode == "workflow_version" and record.get("workflow_version"):
        return str(record["workflow_version"])[:8]
    return "fp-" + str(record["fingerprint"])[:10]


def success(record: Mapping[str, Any], mapping: N8nMapping) -> bool:
    if record["from_node"] != mapping.result_node:
        return False
    value = record["values"].get(mapping.success_field)
    if mapping.success_equals is not None:
        return value == mapping.success_equals
    flag = _flag(value)
    if flag is None:
        raise DataError(f"execution {record['execution']}: {mapping.success_field} = "
                        f"{value!r} is not a boolean")
    return flag


def stage(record: Mapping[str, Any], mapping: N8nMapping, ok: bool) -> str:
    if record["from_node"] != mapping.result_node:
        return f"EXECUTION_{str(record['status']).upper()}"
    if ok:
        return ""
    for name in mapping.stage:
        value = record["values"].get(name)
        if value not in (None, ""):
            return str(value)
    return "UNSPECIFIED"


def _slices(attrs: dict[str, dict[str, Any]], cases: list[str],
            mapping: N8nMapping) -> dict[str, np.ndarray]:
    out: dict[str, np.ndarray] = {}
    for field, kind, thresholds in mapping.slices:
        values = [attrs[c][field] for c in cases]
        if kind == "categorical":
            levels = Counter(_level(v) for v in values)
            names = sorted(levels)
            if len(names) == 2:
                names = [min(names, key=lambda x: (levels[x], x))]
            for level in names:
                out[f"{field}={level}"] = np.array([_level(v) == level for v in values])
        elif kind == "boolean":
            flags = [_flag(v) for v in values]
            if any(f is None for f in flags):
                raise DataError(f"slice {field}: a value is not a boolean")
            out[field] = np.array(flags, dtype=bool)
        else:
            nums = np.array([float(v) for v in values])
            for t in thresholds:
                out[f"{field}>{t:g}"] = nums > t
    for combo in mapping.combinations:
        missing = [c for c in combo if c not in out]
        if missing:
            raise DataError(f"combination {list(combo)}: no slice {missing} (slices: "
                            f"{sorted(out)})")
        out[" & ".join(combo)] = np.logical_and.reduce([out[c] for c in combo])
    return out


def build(snapshot: Mapping[str, Any], mapping: N8nMapping) -> tuple[EvalData, dict[str, Any]]:
    """(data, info): info reports the versions, dropped cases and slices, and attribute
    conflicts."""
    if snapshot["workflow_id"] != mapping.workflow_id:
        raise DataError(f"the snapshot holds workflow {snapshot['workflow_id']}, the mapping "
                        f"names {mapping.workflow_id}")
    missing = set(mapping.fields) - set(snapshot["fields"])
    if missing:
        raise DataError(f"the snapshot was pulled without the fields {sorted(missing)}")
    records = sorted(snapshot["records"], key=lambda r: (str(r["started_at"]),
                                                          int(r["execution"]), r["item"]))
    if not records:
        raise DataError("the snapshot holds no records")
    slice_fields = [f for f, _, _ in mapping.slices]
    attrs: dict[str, dict[str, Any]] = {}
    conflicts: set[str] = set()
    versions: dict[str, dict[str, Any]] = {}
    for r in records:
        case = str(r["values"][mapping.case])
        seen = attrs.setdefault(case, {})
        for f in slice_fields:
            value = r["values"].get(f)
            if value is None:
                continue
            if f in seen and seen[f] != value:
                conflicts.add(case)
            seen[f] = value
        label = version_label(r, mapping)
        v = versions.setdefault(label, {"first_run": r["started_at"], "executions": set(),
                                        "workflow_versions": set()})
        v["executions"].add(r["execution"])
        if r.get("workflow_version"):
            v["workflow_versions"].add(str(r["workflow_version"]))

    incomplete = sorted(c for c, a in attrs.items() if any(f not in a for f in slice_fields))
    cases = sorted(c for c in attrs if c not in set(incomplete))
    if not cases:
        raise DataError("no case has a value of every slice field")
    slices = _slices(attrs, cases, mapping)
    constant = sorted(n for n, v in slices.items() if v.all() or not v.any())
    slices = {n: v for n, v in slices.items() if n not in constant}

    index = {c: i for i, c in enumerate(cases)}
    rows = [r for r in records if str(r["values"][mapping.case]) in index]
    ok = [success(r, mapping) for r in rows]
    labels = [version_label(r, mapping) for r in rows]
    data = EvalData(
        cases=cases, slices=slices,
        case=[index[str(r["values"][mapping.case])] for r in rows],
        version=labels,
        run=["/".join(str(r["values"].get(f, "")) for f in mapping.run) for r in rows],
        success=ok, stage=[stage(r, mapping, s) for r, s in zip(rows, ok, strict=True)],
        versions=[v for v in versions if v in set(labels)],
        source={"mapping": mapping.name, "workflow_id": mapping.workflow_id,
                "snapshot": snapshot["content_hash"], "version_mode": mapping.version_mode})
    info = {
        "records": len(rows), "cases": len(cases),
        "dropped_cases": {"missing_attribute": incomplete},
        "dropped_slices": {"constant": constant},
        # Cases whose attributes differ between runs: the case id was reused for a different
        # case (the latest attributes are used), which makes paired comparisons of it unsound.
        "attribute_conflicts": sorted(conflicts),
        "versions": {k: {"first_run": v["first_run"], "executions": len(v["executions"]),
                         "workflow_versions": sorted(v["workflow_versions"])}
                     for k, v in versions.items()},
        "skipped_executions": len(snapshot.get("skipped", {})),
    }
    return data, info
