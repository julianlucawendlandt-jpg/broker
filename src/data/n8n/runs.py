"""Snapshot + mapping -> run records for the workflow-runs adapter (`data.adapters.workflow`).

One record per snapshot record (an output item of the result node, or the input item of an
execution that stopped before it):

    run         "<execution>/<item>"
    case        the mapped case field
    version     `build.version_label` (fingerprint, n8n's workflowVersionId or a mapped field)
    success     `build.success`; stage `build.stage` for a failure
    attributes  the case input (the input node's first item) when the snapshot has trajectories,
                else the mapped slice fields
    steps       the trajectory's node runs in execution order, field paths without n8n's
                wrapping (`short_name`)
"""
from __future__ import annotations

import json
import os
from collections.abc import Mapping
from typing import Any

from .build import stage, success, version_label
from .mapping import N8nMapping

WRAPPING = (("data.main[][].json.", "out."), ("data.ai_tool[][].json.", "tool_out."),
            ("inputOverride.ai_tool[][].json.", "tool_in."),
            ("data.ai_languageModel[][].json.", "llm_out."),
            ("inputOverride.ai_languageModel[][].json.", "llm_in."),
            ("metadata.subNodeExecutionData.", "agent."))


def short_name(path: str) -> str:
    """A field path without the usual n8n wrapping (and without a leading ".")."""
    path = path.lstrip(".")
    for long, short in WRAPPING:
        if path.startswith(long):
            return short + path[len(long):]
    return path


def run_record(record: Mapping[str, Any], mapping: N8nMapping) -> dict[str, Any]:
    ok = success(record, mapping)
    trajectory = record.get("trajectory")
    if trajectory:
        attributes = dict(trajectory.get("case_input", {}))
        path = [{"step": s["node"], "fields": {short_name(p): v for p, v in s["fields"].items()}}
                for s in trajectory["steps"]]
    else:
        attributes = {f: record["values"][f] for f, _, _ in mapping.slices
                      if record["values"].get(f) is not None}
        path = []
    out = {"run": f"{record['execution']}/{record['item']}",
           "case": str(record["values"][mapping.case]),
           "version": version_label(record, mapping), "success": ok,
           "stage": stage(record, mapping, ok), "attributes": attributes,
           "started_at": str(record["started_at"])}
    if path:
        out["steps"] = path
    return out


def records(snapshot: Mapping[str, Any], mapping: N8nMapping) -> list[dict[str, Any]]:
    """The run records of the snapshot, in the snapshot's order."""
    return [run_record(r, mapping) for r in snapshot["records"]]


def write(folder: str, runs: list[Mapping[str, Any]], dataset_id: str,
          versions: tuple = (), patterns: bool = False) -> str:
    """Write runs.jsonl and manifest.toml (naming patterns.json as the `patterns` annotation
    if `patterns`) into `folder`; return the manifest path."""
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "runs.jsonl"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n"
                         for r in runs))
    lines = ["[dataset]", f"id = {json.dumps(dataset_id)}", 'adapter = "workflow_runs"', ""]
    if versions:
        lines += ["[params]", f"versions = {json.dumps(list(versions))}", ""]
    if patterns:
        lines += ["[annotation]", 'patterns = "patterns.json"', ""]
    lines += ["[[replicates]]", 'id = "runs"', 'kind = "INDEPENDENT"',
              'files = [{ path = "runs.jsonl" }]']
    path = os.path.join(folder, "manifest.toml")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")
    return path
