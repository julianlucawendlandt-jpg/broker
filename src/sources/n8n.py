"""The n8n executions connector (`n8n`): the executions of one workflow, through n8n's public
REST API (`/api/v1`, the key in the X-N8N-API-KEY header).

Data minimisation: only the configured fields of the result node's output items leave this
module. Node outputs, prompts and the workflow definition are dropped right after extraction
(the definition survives only as a fingerprint). With `"trajectory": true`, a record also
carries the run's trajectory: every node run's fields without identifiers, the excluded fields
and the outcome nodes' outputs, long text reduced to a text class. n8n prunes finished
executions after its retention period, so a pull merges with its parent snapshot, and has to run
more often than that.

Config:

    {"base_url": "https://n8n.example.com",          required
     "workflow_id": "TiP7KVqbJcA5xb18",
     "result_node": "Result",                        the node whose output items are records
     "input_node": "Case Input",                     optional: the case of an execution that
                                                     stopped before result_node; required with
                                                     trajectory (the case attributes)
     "case": "case_id",
     "run": ["run_id", "repeat"],                    fields that identify one pass
     "success": "success" | {"field": "outcome", "equals": "success"},
     "stage": ["failed_stage", "outcome"],           optional: a failure's stage, from the first
                                                     of these fields that is not empty
     "version": "fingerprint" | "workflow_version" | {"field": "agent_version"},
     "attributes": ["doc_type", "pages"],            case attributes kept (without trajectory)
     "trajectory": true,
     "outcome_nodes": ["Grade", "Result"],           nodes whose output is the verdict
     "exclude_fields": ["truth_total", "success"]}   names never kept anywhere in a trajectory

version "fingerprint" (the default) hashes the executed workflow definition without its sticky
notes, node positions and ids, so cosmetic edits do not split a version; "workflow_version" is
n8n's workflowVersionId, which changes on every save.

Outputs: `executions.jsonl`, the acquired records (the source of truth; one canonical JSON line
per output item), and `runs.jsonl`, the workflow-runs records derived from them
(`data.adapters.workflow`). The acquisition fields leave out `success.equals`, `version` and
`stage`: they only change runs.jsonl, so changing them needs no new lineage.
"""
from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from data.steps import MAX_TEXT

from . import redact
from .base import PullContext, PullResult
from .errors import UpstreamError
from .http import Auth, HttpClient
from .records import canonical_json, jsonl_line

LEGACY_FORMAT = "n8n-snapshot/1"
PENDING = ("new", "running", "waiting")         # not finished: fetched by a later pull
PAGE = 250
KEY_HEADER = "X-N8N-API-KEY"
EXECUTIONS = "executions.jsonl"
RUNS = "runs.jsonl"
VERSION_MODES = ("fingerprint", "workflow_version")
KEYS = {"base_url", "workflow_id", "result_node", "input_node", "case", "run", "success",
        "stage", "version", "attributes", "trajectory", "outcome_nodes", "exclude_fields"}
RECORD_KEYS = ("execution", "item", "started_at", "status", "workflow_version", "fingerprint",
               "from_node", "values")
# position, id and webhookId are cosmetic; n8n writes rewireOutputLogTo into the executed
# definition of every AI tool the agent called, so it varies with the run, not the workflow.
DROPPED_NODE_KEYS = ("position", "id", "webhookId", "rewireOutputLogTo")
COSMETIC_TYPES = ("n8n-nodes-base.stickyNote",)
# n8n's identifiers and timestamps in a node run: unique per run, never kept in a trajectory.
N8N_DROPPED_KEYS = frozenset({
    "startTime", "executionIndex", "parentExecution", "executionContext", "runtimeData",
    "credentials", "resumeToken", "establishedAt", "id", "executionId", "workflowId",
    "parentExecutionId"})
# Field paths of runs.jsonl drop n8n's wrapping.
WRAPPING = (("data.main[][].json.", "out."), ("data.ai_tool[][].json.", "tool_out."),
            ("inputOverride.ai_tool[][].json.", "tool_in."),
            ("data.ai_languageModel[][].json.", "llm_out."),
            ("inputOverride.ai_languageModel[][].json.", "llm_in."),
            ("metadata.subNodeExecutionData.", "agent."))


# --- Config ------------------------------------------------------------------------------------

@dataclass(frozen=True)
class N8nConfig:
    base_url: str
    workflow_id: str
    result_node: str
    case: str
    run: tuple[str, ...]
    success_field: str
    success_equals: Any          # None: the field is a boolean
    stage: tuple[str, ...]       # fields tried in order for a failed record's stage
    version_mode: str            # fingerprint, workflow_version or field
    version_field: str | None
    attributes: tuple[str, ...]
    input_node: str | None = None
    trajectory: bool = False
    outcome_nodes: tuple[str, ...] = ()
    exclude_fields: tuple[str, ...] = ()

    @property
    def never_kept(self) -> tuple[str, ...]:
        """Field names left out of trajectories: the case and run fields, then exclude_fields."""
        return tuple(dict.fromkeys([self.case, *self.run, *self.exclude_fields]))

    @property
    def fields(self) -> tuple[str, ...]:
        """Every output field a record keeps: case, run, success, stage, version, attributes."""
        names = [self.case, *self.run, self.success_field, *self.stage]
        if self.version_field:
            names.append(self.version_field)
        names += list(self.attributes)
        return tuple(dict.fromkeys(names))

    @property
    def api(self) -> str:
        return self.base_url.rstrip("/") + "/api/v1"


def parse(raw: Mapping[str, Any]) -> tuple[N8nConfig | None, list[str]]:
    """(config, []) or (None, every problem)."""
    if not isinstance(raw, Mapping):
        return None, ["the config is not an object"]
    problems: list[str] = []

    def text(key: str, required: bool = True) -> str | None:
        value = raw.get(key)
        if value is None and not required:
            return None
        if not isinstance(value, str) or not value:
            problems.append(f"{key}: a non-empty string is required")
            return None
        return value

    def names(key: str, single: bool = False) -> tuple[str, ...]:
        value = raw.get(key, [])
        if single and isinstance(value, str):
            value = [value]
        if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
            problems.append(f"{key}: a {'field name or a ' if single else ''}list of names")
            return ()
        return tuple(value)

    base_url, workflow, result, case = (text("base_url"), text("workflow_id"),
                                        text("result_node"), text("case"))
    if base_url is not None and not base_url.startswith(("https://", "http://")):
        problems.append("base_url: an http or https URL is required")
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
            and success["field"] and "equals" in success and set(success) == {"field", "equals"}:
        success_field, equals = success["field"], success["equals"]
    else:
        problems.append('success: a field name or {"field": ..., "equals": ...} is required')

    version = raw.get("version", "fingerprint")
    version_field = None
    if isinstance(version, Mapping) and isinstance(version.get("field"), str) \
            and version["field"] and set(version) == {"field"}:
        mode, version_field = "field", version["field"]
    elif isinstance(version, str) and version in VERSION_MODES:
        mode = version
    else:
        problems.append(f'version: one of {VERSION_MODES} or {{"field": ...}}')
        mode = "fingerprint"

    stage = names("stage", single=True)
    attributes = names("attributes")
    outcome_nodes, exclude_fields = names("outcome_nodes"), names("exclude_fields")
    trajectory = raw.get("trajectory", False)
    if not isinstance(trajectory, bool):
        problems.append("trajectory: true or false")
        trajectory = False
    input_node = text("input_node", required=False)
    if trajectory and not input_node:
        problems.append("trajectory: needs input_node (the case attributes come from it)")
    unknown = set(raw) - KEYS
    if unknown:
        problems.append(f"unknown keys: {sorted(unknown)}")
    if problems:
        return None, problems
    return N8nConfig(base_url=base_url, workflow_id=workflow, result_node=result,  # type: ignore[arg-type]
                     case=case, run=tuple(run), success_field=success_field,  # type: ignore[arg-type]
                     success_equals=equals, stage=stage, version_mode=mode,
                     version_field=version_field, attributes=attributes, input_node=input_node,
                     trajectory=trajectory, outcome_nodes=outcome_nodes,
                     exclude_fields=exclude_fields), []


def config_of(raw: Mapping[str, Any]) -> N8nConfig:
    """The parsed config; ValueError listing every problem."""
    cfg, problems = parse(raw)
    if cfg is None:
        raise ValueError("; ".join(problems))
    return cfg


def trajectory_rules(cfg: N8nConfig) -> dict[str, Any]:
    """What the trajectories leave out; every trajectory of a lineage shares it."""
    return {"never_kept": sorted(cfg.never_kept), "outcome_nodes": sorted(cfg.outcome_nodes),
            "input_node": cfg.input_node, "max_text": MAX_TEXT}


# --- Extraction --------------------------------------------------------------------------------

def fingerprint(workflow: Mapping[str, Any]) -> str:
    """sha256 of the executed workflow definition without its cosmetic parts (sticky notes,
    node positions, ids and webhook ids, settings, name)."""
    nodes = []
    for node in workflow.get("nodes", []):
        if node.get("type") in COSMETIC_TYPES:
            continue
        nodes.append({k: v for k, v in node.items() if k not in DROPPED_NODE_KEYS})
    nodes.sort(key=lambda n: str(n.get("name")))
    text = json.dumps({"nodes": nodes, "connections": workflow.get("connections", {})},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _items(run_data: Mapping[str, Any], node: str | None) -> list[Mapping[str, Any]] | None:
    """The output items (json) of the node's last run, main output 0; None if it did not
    run."""
    if not node or node not in run_data or not run_data[node]:
        return None
    main = (run_data[node][-1].get("data") or {}).get("main") or []
    if not main or main[0] is None:
        return []
    return [item.get("json", {}) for item in main[0]]


def _run_data(execution: Mapping[str, Any]) -> Mapping[str, Any]:
    return ((execution.get("data") or {}).get("resultData") or {}).get("runData") or {}


def steps(run_data: Mapping[str, Any], skip: frozenset[str],
          outcome_nodes: Iterable[str]) -> list[dict[str, Any]]:
    """The node runs in execution order, each {"node": name, "fields": {path: value}}. The
    output data of `outcome_nodes` is left out."""
    outcome = set(outcome_nodes)
    found = []
    for node, runs in run_data.items():
        for k, run in enumerate(runs or []):
            entry = {key: value for key, value in run.items()
                     if not (node in outcome and key == "data")}
            index = run.get("executionIndex")
            found.append(((index is None, index if index is not None else 0, node, k),
                          {"node": node,
                           "fields": redact.flatten(entry, skip, N8N_DROPPED_KEYS)}))
    found.sort(key=lambda t: t[0])
    return [step for _, step in found]


def case_input(run_data: Mapping[str, Any], node: str | None,
               skip: frozenset[str]) -> dict[str, Any]:
    """The fields of the first item the input node produced (the case the workflow received),
    flattened with the same rules as the steps."""
    if not node or not run_data.get(node):
        return {}
    main = (run_data[node][0].get("data") or {}).get("main") or [[]]
    items = main[0] or []
    if not items:
        return {}
    flat = redact.flatten(items[0].get("json", {}), skip, N8N_DROPPED_KEYS)
    return {p.lstrip("."): v for p, v in flat.items()}


def trajectory(execution: Mapping[str, Any], cfg: N8nConfig) -> dict[str, Any]:
    """{"steps": [...], "case_input": {...}} of one execution."""
    skip = frozenset(cfg.never_kept)
    run_data = _run_data(execution)
    return {"steps": steps(run_data, skip, cfg.outcome_nodes),
            "case_input": case_input(run_data, cfg.input_node, skip)}


def extract(execution: Mapping[str, Any], cfg: N8nConfig) -> tuple[list[dict], str | None]:
    """(records, skip reason): one record per output item of the result node, or, when the
    result node did not run, one per item of the input node with the execution's status as the
    outcome. Only the configured fields are kept."""
    run_data = _run_data(execution)
    base = {"execution": str(execution.get("id")), "started_at": execution.get("startedAt"),
            "status": execution.get("status"),
            "workflow_version": execution.get("workflowVersionId"),
            "fingerprint": fingerprint(execution.get("workflowData") or {})}
    items = _items(run_data, cfg.result_node)
    source = cfg.result_node
    if not items:
        items = _items(run_data, cfg.input_node)
        source = cfg.input_node or ""
        if not items:
            return [], f"neither {cfg.result_node!r} nor the input node produced items"
    path = trajectory(execution, cfg) if cfg.trajectory else None
    records = []
    for i, item in enumerate(items):
        values = {f: item[f] for f in cfg.fields if f in item}
        if cfg.case not in values:
            continue
        record = {**base, "item": i, "from_node": source, "values": values}
        if path is not None:
            record["trajectory"] = path
        records.append(record)
    if not records:
        return [], f"no item of {source!r} has the case field {cfg.case!r}"
    return records, None


def order(records: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return sorted(records, key=lambda r: (str(r["started_at"]), int(r["execution"]), r["item"]))


# --- Run records -------------------------------------------------------------------------------

def _flag(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float) and value in (0, 1):
        return bool(value)
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    return None


def version_label(record: Mapping[str, Any], cfg: N8nConfig) -> str:
    if cfg.version_mode == "field":
        value = record["values"].get(cfg.version_field)
        return "UNKNOWN" if value is None else str(value)
    if cfg.version_mode == "workflow_version" and record.get("workflow_version"):
        return str(record["workflow_version"])[:8]
    return "fp-" + str(record["fingerprint"])[:10]


def success(record: Mapping[str, Any], cfg: N8nConfig) -> bool:
    """Whether the record is a success; a record taken from the input node never is.
    ValueError for a success field that is not a boolean."""
    if record["from_node"] != cfg.result_node:
        return False
    value = record["values"].get(cfg.success_field)
    if cfg.success_equals is not None:
        return value == cfg.success_equals
    flag = _flag(value)
    if flag is None:
        raise ValueError(f"execution {record['execution']}: {cfg.success_field} = {value!r} is "
                         "not a boolean")
    return flag


def stage(record: Mapping[str, Any], cfg: N8nConfig, ok: bool) -> str:
    if record["from_node"] != cfg.result_node:
        return f"EXECUTION_{str(record['status']).upper()}"
    if ok:
        return ""
    for name in cfg.stage:
        value = record["values"].get(name)
        if value not in (None, ""):
            return str(value)
    return "UNSPECIFIED"


def short_name(path: str) -> str:
    """A field path without the usual n8n wrapping (and without a leading ".")."""
    path = path.lstrip(".")
    for long, short in WRAPPING:
        if path.startswith(long):
            return short + path[len(long):]
    return path


def run_record(record: Mapping[str, Any], cfg: N8nConfig) -> dict[str, Any]:
    """The workflow-runs record of an acquired record: run "<execution>/<item>", case, version,
    success and stage, attributes (the case input with trajectories, else the configured
    attributes) and steps (the trajectory's node runs without n8n's wrapping)."""
    ok = success(record, cfg)
    path_ = record.get("trajectory")
    if path_:
        attributes = dict(path_.get("case_input", {}))
        path = [{"step": s["node"], "fields": {short_name(p): v for p, v in s["fields"].items()}}
                for s in path_["steps"]]
    else:
        attributes = {f: record["values"][f] for f in cfg.attributes
                      if record["values"].get(f) is not None}
        path = []
    out = {"run": f"{record['execution']}/{record['item']}",
           "case": str(record["values"][cfg.case]),
           "version": version_label(record, cfg), "success": ok,
           "stage": stage(record, cfg, ok), "attributes": attributes,
           "started_at": str(record["started_at"])}
    if path:
        out["steps"] = path
    return out


def runs_bytes(records: Iterable[Mapping[str, Any]], cfg: N8nConfig) -> bytes:
    """runs.jsonl: json.dumps(record, sort_keys=True, ensure_ascii=False) per line, byte-equal
    to what the removed `python -m data.n8n runs` wrote (parity test N2)."""
    return "".join(json.dumps(run_record(r, cfg), sort_keys=True, ensure_ascii=False) + "\n"
                   for r in records).encode("utf-8")


def executions_bytes(records: Iterable[Mapping[str, Any]]) -> bytes:
    return b"".join(jsonl_line(r) for r in records)


# --- The API -----------------------------------------------------------------------------------

def list_executions(http: HttpClient, cfg: N8nConfig) -> Iterator[Mapping[str, Any]]:
    """Every execution of the workflow n8n still holds (summaries, newest first)."""
    cursor = None
    while True:
        params: dict[str, Any] = {"workflowId": cfg.workflow_id, "limit": PAGE}
        if cursor:
            params["cursor"] = cursor
        page = http.get_json(cfg.api + "/executions", params=params)
        if not isinstance(page, Mapping) or not isinstance(page.get("data", []), list):
            raise UpstreamError(f"GET {cfg.api}/executions: not a page of executions")
        yield from page.get("data", [])
        cursor = page.get("nextCursor")
        if not cursor:
            return


def get_execution(http: HttpClient, cfg: N8nConfig, execution_id: str) -> Mapping[str, Any]:
    found = http.get_json(f"{cfg.api}/executions/{execution_id}",
                          params={"includeData": "true"})
    if not isinstance(found, Mapping):
        raise UpstreamError(f"GET {cfg.api}/executions/{execution_id}: not an execution")
    return found


# --- The connector -----------------------------------------------------------------------------

class N8nConnector:
    kind = "n8n"
    version = "1"

    def check_config(self, config: Mapping[str, Any]) -> list[str]:
        return parse(config)[1]

    def needs_secret(self, config: Mapping[str, Any]) -> bool:
        return True

    def merges(self, config: Mapping[str, Any]) -> bool:
        return True

    def outputs(self, config: Mapping[str, Any]) -> tuple[str, ...]:
        return (EXECUTIONS, RUNS)

    def acquisition_fields(self, config: Mapping[str, Any]) -> Mapping[str, Any]:
        cfg = config_of(config)
        return {"base_url": cfg.base_url.rstrip("/"), "workflow_id": cfg.workflow_id,
                "result_node": cfg.result_node, "input_node": cfg.input_node,
                "fields": sorted(cfg.fields), "trajectory": cfg.trajectory,
                "never_kept": sorted(cfg.never_kept),
                "outcome_nodes": sorted(cfg.outcome_nodes), "max_text": MAX_TEXT}

    def default_template(self, config: Mapping[str, Any], name: str) -> str | None:
        return ("[dataset]\n"
                f"id = {json.dumps(name, ensure_ascii=False)}\n"
                'adapter = "workflow_runs"\n'
                "\n"
                "[[replicates]]\n"
                'id = "runs"\n'
                'kind = "INDEPENDENT"\n'
                f'files = [{{ path = "{RUNS}" }}]\n')

    def pull(self, ctx: PullContext) -> PullResult:
        """Fetch every finished execution the parent lacks, merge, and write both outputs."""
        cfg = config_of(ctx.config)
        if not ctx.secret:
            raise ValueError("the source has no secret (the n8n API key)")
        ctx.http.authorize(Auth.for_url("header", KEY_HEADER, ctx.secret, cfg.api))
        skipped: dict[str, str] = dict(ctx.state.get("skipped", {}))
        records: list[Mapping[str, Any]] = []
        if ctx.parent is not None and EXECUTIONS in ctx.parent.relpaths():
            with ctx.parent.open(EXECUTIONS) as fh:
                records = [json.loads(line) for line in fh if line.strip()]
        known = {str(r["execution"]) for r in records} | set(skipped)
        todo, pending = [], 0
        for summary in list_executions(ctx.http, cfg):
            if summary.get("status") in PENDING:
                pending += 1
            elif str(summary["id"]) not in known:
                todo.append(str(summary["id"]))
        ctx.progress(f"{len(todo)} new executions, {pending} not finished",
                     {"new": len(todo), "pending": pending})
        added: list[Mapping[str, Any]] = []
        for i, execution_id in enumerate(sorted(todo, key=int)):
            found, reason = extract(get_execution(ctx.http, cfg, execution_id), cfg)
            if reason:
                skipped[execution_id] = reason
            added += found
            if (i + 1) % 100 == 0:
                ctx.progress(f"{i + 1} / {len(todo)}", {"done": i + 1, "new": len(todo)})
        merged = order([*records, *added])
        _write(ctx.out_dir, EXECUTIONS, executions_bytes(merged))
        _write(ctx.out_dir, RUNS, runs_bytes(merged, cfg))
        return PullResult(state={"skipped": skipped},
                          stats={"new": len(todo), "pending": pending, "skipped": len(skipped),
                                 "records": len(merged)})


def _write(folder: str, name: str, data: bytes) -> None:
    with open(os.path.join(folder, name), "wb") as fh:
        fh.write(data)


# --- Snapshot files of the old command line ----------------------------------------------------

def records_hash(records: list[Mapping[str, Any]]) -> str:
    """The content_hash of an n8n-snapshot/1 file."""
    return hashlib.sha256(canonical_json(records).encode("utf-8")).hexdigest()


def from_legacy(snapshot: Mapping[str, Any],
                config: Mapping[str, Any]) -> tuple[dict[str, bytes], dict[str, Any]]:
    """The files (executions.jsonl, runs.jsonl) and connector state of a source's first
    snapshot, from an n8n-snapshot/1 file written by `python -m data.n8n pull`, which may hold
    executions n8n has pruned since. ValueError unless the format, the content hash and the
    workflow match, the file holds every configured field, and (with trajectories) its
    trajectory rules equal the config's. Of each record's values only the configured fields are
    kept; without trajectories in the config, the trajectories are dropped."""
    cfg = config_of(config)
    problems = []
    if snapshot.get("format") != LEGACY_FORMAT:
        raise ValueError(f"not an {LEGACY_FORMAT} file")
    records = snapshot.get("records")
    if not isinstance(records, list) or snapshot.get("content_hash") != records_hash(records):
        raise ValueError("the records do not match the file's content hash")
    if snapshot.get("workflow_id") != cfg.workflow_id:
        problems.append(f"the file holds workflow {snapshot.get('workflow_id')!r}, the config "
                        f"names {cfg.workflow_id!r}")
    missing = sorted(set(cfg.fields) - set(snapshot.get("fields", [])))
    if missing:
        problems.append(f"the file was pulled without the fields {missing}")
    if cfg.trajectory and snapshot.get("trajectory") != trajectory_rules(cfg):
        problems.append("the file was pulled without trajectories or with other exclusions")
    if problems:
        raise ValueError("; ".join(problems))
    kept = []
    for r in records:
        needed = [*RECORD_KEYS, "trajectory"] if cfg.trajectory else RECORD_KEYS
        lacking = [k for k in needed if k not in r]
        if lacking:
            raise ValueError(f"record {r.get('execution')!r} lacks {lacking}")
        record = {k: r[k] for k in RECORD_KEYS}
        record["values"] = {f: r["values"][f] for f in cfg.fields if f in r["values"]}
        if cfg.trajectory:
            record["trajectory"] = r["trajectory"]
        kept.append(record)
    kept = order(kept)
    files = {EXECUTIONS: executions_bytes(kept), RUNS: runs_bytes(kept, cfg)}
    return files, {"skipped": dict(snapshot.get("skipped", {}))}

