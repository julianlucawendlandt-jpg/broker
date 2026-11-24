"""The per-workflow mapping: which node of an execution holds the record, and which of its fields
are the case, the outcome, the run, the version and the slice attributes.

A mapping is a JSON file:

    {
      "name": "invoice-testbed",
      "workflow_id": "TiP7KVqbJcA5xb18",
      "base_url": "https://n8n.example.com",           optional (else N8N_BASE_URL)
      "result_node": "Result",                          the node whose output items are records
      "input_node": "Case Input",                       optional: where to find the case of an
                                                        execution that failed before result_node
      "case": "case_id",
      "run": ["run_id", "repeat"],                      fields that identify one pass
      "success": "success"                              a boolean field, or
                 {"field": "outcome", "equals": "success"},
      "stage": ["failed_stage", "outcome"],             optional: the failure stage, from the
                                                        first of these fields that is not empty
      "version": "fingerprint" | "workflow_version" | {"field": "agent_version"},
      "slices": {"doc_type": "categorical", "has_tables": "boolean",
                 "pages": {"above": [20]}},
      "combinations": [["doc_type=pdf_scanned", "pages>20"]]
    }

version "fingerprint" (the default) hashes the executed workflow definition without its sticky
notes, node positions and node ids, so cosmetic edits do not split a version; "workflow_version"
uses n8n's workflowVersionId, which changes on every save.

For step discovery (`python -m data.n8n discover`) the snapshot also keeps each run's
trajectory (`trajectory`):

      "trajectory": true,
      "outcome_nodes": ["Grade", "Result"],             nodes whose output data is the verdict,
                                                        not the workflow's behaviour
      "exclude_fields": ["truth_total", "success"]      field names never kept, anywhere: the
                                                        grader's fields, the correct answer, a
                                                        simulator's internals, case-generator
                                                        labels

`slices` and `combinations` are not needed there: case attributes come from the input node.
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ..contracts import DataError

VERSION_MODES = ("fingerprint", "workflow_version")
SLICE_KINDS = ("categorical", "boolean")


class MappingError(DataError):
    """The mapping file is invalid; the message lists every problem."""


@dataclass(frozen=True)
class N8nMapping:
    name: str
    workflow_id: str
    result_node: str
    case: str
    run: tuple
    success_field: str
    success_equals: Any          # None: the field is a boolean
    stage: tuple                 # fields tried in order for a failed record's stage
    version_mode: str            # fingerprint, workflow_version or field
    version_field: str | None
    slices: tuple                # (field, kind, thresholds)
    combinations: tuple          # tuples of slice names
    input_node: str | None = None
    base_url: str | None = None
    trajectory: bool = False
    outcome_nodes: tuple = ()
    exclude_fields: tuple = ()

    @property
    def never_kept(self) -> tuple:
        """Field names left out of trajectories: the case and run fields, then exclude_fields."""
        return tuple(dict.fromkeys([self.case, *self.run, *self.exclude_fields]))

    @property
    def fields(self) -> tuple:
        """Every output field the snapshot keeps."""
        names = [self.case, *self.run, self.success_field]
        names += list(self.stage)
        if self.version_field:
            names.append(self.version_field)
        names += [f for f, _, _ in self.slices]
        return tuple(dict.fromkeys(names))


def parse(raw: Mapping[str, Any]) -> N8nMapping:
    problems = []

    def text(key: str, required: bool = True) -> str | None:
        value = raw.get(key)
        if value is None and not required:
            return None
        if not isinstance(value, str) or not value:
            problems.append(f"{key}: a non-empty string is required")
            return None
        return value

    name, workflow, result, case = (text("name"), text("workflow_id"), text("result_node"),
                                    text("case"))
    run = raw.get("run", [])
    if isinstance(run, str):
        run = [run]
    if not isinstance(run, list) or not run or not all(isinstance(r, str) and r for r in run):
        problems.append("run: a field name or a non-empty list of field names is required")
        run = []

    success = raw.get("success")
    success_field, equals = None, None
    if isinstance(success, str) and success:
        success_field = success
    elif isinstance(success, Mapping) and isinstance(success.get("field"), str) \
            and "equals" in success:
        success_field, equals = success["field"], success["equals"]
    else:
        problems.append('success: a field name or {"field": ..., "equals": ...} is required')

    version = raw.get("version", "fingerprint")
    version_field = None
    if isinstance(version, Mapping) and isinstance(version.get("field"), str):
        mode, version_field = "field", version["field"]
    elif version in VERSION_MODES:
        mode = version
    else:
        problems.append(f'version: one of {VERSION_MODES} or {{"field": ...}}')
        mode = "fingerprint"

    slices = []
    for field, kind in dict(raw.get("slices", {})).items():
        if kind in SLICE_KINDS:
            slices.append((field, kind, ()))
        elif isinstance(kind, Mapping) and isinstance(kind.get("above"), list) and \
                kind["above"] and all(isinstance(t, int | float) for t in kind["above"]):
            slices.append((field, "above", tuple(kind["above"])))
        else:
            problems.append(f"slices.{field}: 'categorical', 'boolean' or {{\"above\": [...]}}")
    combinations = []
    for combo in raw.get("combinations", []):
        if not isinstance(combo, list) or len(combo) < 2 or \
                not all(isinstance(c, str) for c in combo):
            problems.append(f"combinations: {combo!r} is not a list of two or more slice names")
        else:
            combinations.append(tuple(combo))
    stage = raw.get("stage", [])
    if isinstance(stage, str):
        stage = [stage]
    if not isinstance(stage, list) or not all(isinstance(x, str) and x for x in stage):
        problems.append("stage: a field name or a list of field names")
        stage = []
    trajectory = raw.get("trajectory", False)
    if not isinstance(trajectory, bool):
        problems.append("trajectory: true or false")
        trajectory = False
    lists = {}
    for key in ("outcome_nodes", "exclude_fields"):
        value = raw.get(key, [])
        if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
            problems.append(f"{key}: a list of names")
            value = []
        lists[key] = tuple(value)
    if trajectory and not raw.get("input_node"):
        problems.append("trajectory: needs input_node (the case attributes come from it)")
    unknown = set(raw) - {"name", "workflow_id", "base_url", "result_node", "input_node", "case",
                          "run", "success", "stage", "version", "slices", "combinations",
                          "trajectory", "outcome_nodes", "exclude_fields"}
    if unknown:
        problems.append(f"unknown keys: {sorted(unknown)}")
    if problems:
        raise MappingError("; ".join(problems))
    return N8nMapping(name=name, workflow_id=workflow, result_node=result, case=case,  # type: ignore[arg-type]
                      run=tuple(run), success_field=success_field,  # type: ignore[arg-type]
                      success_equals=equals, stage=tuple(stage), version_mode=mode,
                      version_field=version_field, slices=tuple(slices),
                      combinations=tuple(combinations), input_node=text("input_node", False),
                      base_url=text("base_url", False), trajectory=trajectory,
                      outcome_nodes=lists["outcome_nodes"],
                      exclude_fields=lists["exclude_fields"])


def load(path: str) -> N8nMapping:
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, json.JSONDecodeError) as err:
        raise MappingError(f"{path}: {err}") from err
    if not isinstance(raw, Mapping):
        raise MappingError(f"{path}: a JSON object is required")
    return parse(raw)
