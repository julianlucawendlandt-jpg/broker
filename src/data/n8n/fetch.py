"""Pull executions of one workflow from n8n's public REST API into a snapshot file.

Only the mapped fields of each record leave this module: an execution's node outputs, prompts
and workflow definition are dropped right after extraction (the definition survives only as a
fingerprint). With `"trajectory": true` in the mapping, each record also carries the run's
trajectory (`trajectory.extract`: every node run's fields without identifiers, the mapping's
excluded fields and the outcome nodes' outputs, long text reduced to a class). The snapshot merges with what an earlier pull saved, because n8n prunes finished
executions after its retention period.

Snapshot file (JSON):

    {"format": "n8n-snapshot/1", "workflow_id": ..., "fields": [...],
     "records": [{"execution": "88537", "item": 0, "started_at": "...", "status": "success",
                  "workflow_version": "991d07b3-...", "fingerprint": "<sha256>",
                  "from_node": "Result", "values": {<mapped field>: <value>}}, ...],
     "skipped": {"<execution id>": "<reason>"},
     "content_hash": "<sha256 of the records>"}
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator, Mapping
from typing import Any

from ..contracts import DataError
from . import trajectory
from .mapping import N8nMapping

FORMAT = "n8n-snapshot/1"
PENDING = ("new", "running", "waiting")         # not finished: fetched by a later pull
PAGE = 250
KEY_VARIABLE = "N8N_API_KEY"
URL_VARIABLE = "N8N_BASE_URL"
# position, id and webhookId are cosmetic; n8n writes rewireOutputLogTo into the executed
# definition of every AI tool the agent called, so it varies with the run, not the workflow.
DROPPED_NODE_KEYS = ("position", "id", "webhookId", "rewireOutputLogTo")
COSMETIC_TYPES = ("n8n-nodes-base.stickyNote",)


class N8nError(DataError):
    """The n8n API refused a request or returned something unexpected."""


class Client:
    """Minimal client of n8n's public API (`/api/v1`). The key is sent as X-N8N-API-KEY and is
    never logged or stored."""

    def __init__(self, base_url: str, api_key: str, timeout: float = 60.0, retries: int = 3):
        if not api_key:
            raise N8nError(f"no API key: set the {KEY_VARIABLE} environment variable")
        self.base = base_url.rstrip("/") + "/api/v1"
        self._key = api_key
        self.timeout, self.retries = timeout, retries

    @classmethod
    def from_env(cls, base_url: str | None) -> Client:
        url = base_url or os.environ.get(URL_VARIABLE)
        if not url:
            raise N8nError(f"no base URL: put base_url in the mapping or set {URL_VARIABLE}")
        return cls(url, os.environ.get(KEY_VARIABLE, ""))

    def get(self, path: str, **query: Any) -> Any:
        url = self.base + path
        query = {k: v for k, v in query.items() if v is not None}
        if query:
            url += "?" + urllib.parse.urlencode(query)
        request = urllib.request.Request(url, headers={"X-N8N-API-KEY": self._key,
                                                       "Accept": "application/json"})
        for attempt in range(self.retries + 1):
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    return json.load(response)
            except urllib.error.HTTPError as err:
                if err.code < 500 or attempt == self.retries:
                    raise N8nError(f"GET {path}: HTTP {err.code} {err.reason}") from None
            except (urllib.error.URLError, TimeoutError) as err:
                if attempt == self.retries:
                    raise N8nError(f"GET {path}: {err}") from None
            time.sleep(2 ** attempt)
        raise AssertionError("unreachable")

    def executions(self, workflow_id: str) -> Iterator[Mapping[str, Any]]:
        """Every execution of the workflow n8n still holds (summaries, newest first)."""
        cursor = None
        while True:
            page = self.get("/executions", workflowId=workflow_id, limit=PAGE, cursor=cursor)
            yield from page.get("data", [])
            cursor = page.get("nextCursor")
            if not cursor:
                return

    def execution(self, execution_id: str) -> Mapping[str, Any]:
        return self.get(f"/executions/{execution_id}", includeData="true")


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


def extract(execution: Mapping[str, Any], mapping: N8nMapping) -> tuple[list[dict], str | None]:
    """(records, skip reason): one record per output item of the result node, or, when the
    result node did not run, one per item of the input node with the execution's status as
    the outcome. Only the mapped fields are kept."""
    run_data = ((execution.get("data") or {}).get("resultData") or {}).get("runData") or {}
    base = {"execution": str(execution.get("id")), "started_at": execution.get("startedAt"),
            "status": execution.get("status"),
            "workflow_version": execution.get("workflowVersionId"),
            "fingerprint": fingerprint(execution.get("workflowData") or {})}
    items = _items(run_data, mapping.result_node)
    source = mapping.result_node
    if not items:
        items = _items(run_data, mapping.input_node)
        source = mapping.input_node or ""
        if not items:
            return [], f"neither {mapping.result_node!r} nor the input node produced items"
    path = None
    if mapping.trajectory:
        path = trajectory.extract(execution, mapping.never_kept, mapping.outcome_nodes,
                                  mapping.input_node)
    records = []
    for i, item in enumerate(items):
        values = {f: item[f] for f in mapping.fields if f in item}
        if mapping.case not in values:
            continue
        record = {**base, "item": i, "from_node": source, "values": values}
        if path is not None:
            record["trajectory"] = path
        records.append(record)
    if not records:
        return [], f"no item of {source!r} has the case field {mapping.case!r}"
    return records, None


def records_hash(records: list[Mapping[str, Any]]) -> str:
    text = json.dumps(records, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        snap = json.load(f)
    if snap.get("format") != FORMAT:
        raise DataError(f"{path}: not an {FORMAT} snapshot")
    if snap.get("content_hash") != records_hash(snap["records"]):
        raise DataError(f"{path}: the records do not match the snapshot's content hash")
    return snap


def write(path: str, snap: Mapping[str, Any]) -> None:
    """Atomic write (a temporary file renamed over the target)."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(snap, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def _trajectory_rules(mapping: N8nMapping) -> dict[str, Any]:
    """What a snapshot's trajectories left out; all of a snapshot's trajectories share it."""
    return {"never_kept": sorted(mapping.never_kept),
            "outcome_nodes": sorted(mapping.outcome_nodes), "input_node": mapping.input_node,
            "max_text": trajectory.MAX_TEXT}


def pull(client: Client, mapping: N8nMapping, path: str,
         progress: Callable[[str], Any] | None = None) -> dict[str, Any]:
    """Fetch every finished execution of the mapping's workflow the snapshot lacks, merge and
    write the snapshot. Returns {"new": n, "pending": n, "skipped": n, "records": n}."""
    say = progress or (lambda _text: None)
    if os.path.exists(path):
        snap = load(path)
        if snap["workflow_id"] != mapping.workflow_id:
            raise DataError(f"{path} holds workflow {snap['workflow_id']}, the mapping names "
                            f"{mapping.workflow_id}")
        missing = set(mapping.fields) - set(snap["fields"])
        if missing:
            raise DataError(f"{path} was pulled without the fields {sorted(missing)}; pull "
                            "into a new snapshot")
        if mapping.trajectory and snap.get("trajectory") != _trajectory_rules(mapping):
            raise DataError(f"{path} was pulled without trajectories or with other exclusions; "
                            "pull into a new snapshot")
    else:
        snap = {"format": FORMAT, "workflow_id": mapping.workflow_id,
                "fields": list(mapping.fields), "records": [], "skipped": {}}
        if mapping.trajectory:
            snap["trajectory"] = _trajectory_rules(mapping)
    known = {r["execution"] for r in snap["records"]} | set(snap["skipped"])
    todo, pending = [], 0
    for summary in client.executions(mapping.workflow_id):
        if summary.get("status") in PENDING:
            pending += 1
        elif str(summary["id"]) not in known:
            todo.append(str(summary["id"]))
    say(f"{len(todo)} new executions, {pending} not finished")
    records = list(snap["records"])
    skipped = dict(snap["skipped"])
    for i, execution_id in enumerate(sorted(todo, key=int)):
        found, reason = extract(client.execution(execution_id), mapping)
        if reason:
            skipped[execution_id] = reason
        records += found
        if (i + 1) % 100 == 0:
            say(f"{i + 1} / {len(todo)}")
    records.sort(key=lambda r: (str(r["started_at"]), int(r["execution"]), r["item"]))
    snap = {**snap, "fields": sorted(set(snap["fields"]) | set(mapping.fields)),
            "records": records, "skipped": skipped, "content_hash": records_hash(records)}
    write(path, snap)
    return {"new": len(todo), "pending": pending, "skipped": len(skipped),
            "records": len(records)}
