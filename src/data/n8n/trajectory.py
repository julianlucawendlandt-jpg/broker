"""An execution's trajectory: every node run in execution order, each as its flattened fields.

This is what the snapshot keeps of a run beyond the mapped record (mapping `"trajectory": true`),
and what `encode` turns into aligned strands. Nothing here knows a workflow; what is left out is
decided by generic rules plus the mapping's lists:

- identifiers and timestamps: execution, workflow and tool-call ids, resume tokens, start
  times, the parent execution and the encrypted credentials blob (keys in DROPPED_KEYS, and any
  value that looks like an id: a UUID, a `call_...` id, a long hex or base64 token). They are
  unique per run, so a model could memorise them.
- the case and run fields of the mapping, wherever they appear (the case id is the group, not a
  feature).
- `exclude_fields`: any field (or subtree) with one of these names, anywhere: the grader's
  verdict, the correct answer, a simulator's random draws, labels of the case generator.
- `outcome_nodes`: the output data of these nodes (the grading and result nodes); their step
  stays in the trajectory.
- long text (over MAX_TEXT characters, e.g. a prompt) is reduced to a text class at once, so
  prompts and documents never reach the snapshot.

The position of a step is its node run's `executionIndex`; `executionTime` stays a field.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

MAX_TEXT = 200
DROPPED_KEYS = frozenset({
    "startTime", "executionIndex", "parentExecution", "executionContext", "runtimeData",
    "credentials", "resumeToken", "establishedAt", "id", "executionId", "workflowId",
    "parentExecutionId"})
ID_VALUE = re.compile(
    r"\A(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"   # UUID
    r"|call_[A-Za-z0-9]{8,}"                                                  # tool-call id
    r"|[0-9a-fA-F]{16,}"                                                      # hex token
    r"|(?=[^ ]*\d)(?=[^ ]*[A-Za-z])[A-Za-z0-9+/=_-]{32,})\Z")                 # base64 token


def text_class(text: str) -> str:
    """A coarse class of a text: its length (S < 20, M < 200, L) and whether digits make up
    more than half of it (d) or not (t)."""
    n = len(text)
    digits = sum(ch.isdigit() for ch in text)
    return f"<text {'S' if n < 20 else 'M' if n < MAX_TEXT else 'L'}{'d' if digits * 2 > n else 't'}>"


def _scalar(value: Any) -> Any:
    """The stored form of a leaf: None for an id-like string, a text class for long text."""
    if isinstance(value, str):
        if ID_VALUE.match(value):
            return None
        if len(value) > MAX_TEXT:
            return text_class(value)
    return value


def flatten(obj: Any, skip: frozenset, path: str = "") -> dict[str, Any]:
    """{path: value} of the leaves, lists as `[]` (several leaves on one path are joined with
    "|", in order). Keys in DROPPED_KEYS or `skip` are left out with their subtrees; id-like
    values are left out."""
    out: dict[str, Any] = {}

    def walk(x: Any, p: str) -> None:
        if isinstance(x, Mapping):
            for k, v in x.items():
                if k in DROPPED_KEYS or k in skip:
                    continue
                walk(v, f"{p}.{k}")
        elif isinstance(x, list):
            for v in x:
                walk(v, f"{p}[]")
        else:
            v = _scalar(x)
            if v is None and x is not None:
                return
            if p in out:
                out[p] = f"{out[p]}|{v}"
            else:
                out[p] = v

    walk(obj, path)
    return out


def steps(run_data: Mapping[str, Any], skip: frozenset,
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
                          {"node": node, "fields": flatten(entry, skip)}))
    found.sort(key=lambda t: t[0])
    return [step for _, step in found]


def case_input(run_data: Mapping[str, Any], node: str | None, skip: frozenset) -> dict[str, Any]:
    """The fields of the first item the input node produced (the case the workflow received),
    flattened, with the same rules as the steps."""
    if not node or not run_data.get(node):
        return {}
    main = (run_data[node][0].get("data") or {}).get("main") or [[]]
    items = main[0] or []
    if not items:
        return {}
    return {p.lstrip("."): v for p, v in flatten(items[0].get("json", {}), skip).items()}


def extract(execution: Mapping[str, Any], skip: Iterable[str], outcome_nodes: Iterable[str],
            input_node: str | None) -> dict[str, Any]:
    """{"steps": [...], "case_input": {...}} of one execution."""
    skip = frozenset(skip)
    run_data = ((execution.get("data") or {}).get("resultData") or {}).get("runData") or {}
    return {"steps": steps(run_data, skip, outcome_nodes),
            "case_input": case_input(run_data, input_node, skip)}
