"""The n8n connector (sources.n8n, docs/STORAGE.md section 9.7): the config, the fingerprint,
extraction and trajectories, and the parity tests N1 to N4 against the old `data.n8n` modules.

The goldens in test/n8n_parity were written by the old modules (`fetch.extract`, `fetch.pull`,
`runs.write`) from the synthetic executions in executions.json, before `data.n8n` was deleted:

    extract_<config>.json      {execution id: [records, skip reason]}       N1
    runs_<config>.jsonl        `python -m data.n8n runs` after one pull      N2
    merge.json                 two pulls, executions pruned in between       N3
    legacy_snapshot.json       the n8n-snapshot/1 file of the first pull     N4

No network: the API is a local server (fake_api)."""
from __future__ import annotations

import json
import os

import pytest

from fake_api import FakeApi, ParentFiles, n8n
from sources import base
from sources import n8n as conn
from sources.base import PullContext
from sources.errors import UpstreamError
from sources.http import Budget, HttpClient

PARITY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "n8n_parity")
KEY = "test-key"
# The old mappings of the goldens, as connector configs: no name, slices become attributes.
TRAJECTORY = {"workflow_id": "W1", "result_node": "Result", "input_node": "Case Input",
              "case": "case_id", "run": ["run_id", "repeat"], "success": "success",
              "stage": ["failed_stage"], "version": "fingerprint", "trajectory": True,
              "outcome_nodes": ["Grade", "Result"],
              "exclude_fields": ["truth_total", "success", "failed_stage", "trap"]}
FLAT = {"workflow_id": "W1", "result_node": "Result", "input_node": "Case Input",
        "case": "case_id", "run": ["run_id", "repeat"],
        "success": {"field": "outcome", "equals": "ok"}, "stage": ["failed_stage", "outcome"],
        "version": {"field": "agent_version"}, "attributes": ["doc_type", "pages"]}
CONFIGS = {"trajectory": TRAJECTORY, "flat": FLAT}


def golden(name: str):
    path = os.path.join(PARITY, name)
    if name.endswith(".jsonl"):
        with open(path, "rb") as fh:
            return fh.read()
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


EXECUTIONS = golden("executions.json")


def config(raw, base_url="https://n8n.example.com"):
    return {**raw, "base_url": base_url}


def pull(api_url, raw, out_dir, parent=None, state=None):
    """One connector pull against the fake API; (result, {relpath: bytes})."""
    os.makedirs(out_dir, exist_ok=True)
    with HttpClient(timeout=10, max_response_bytes=1 << 26, budget=Budget(1 << 30),
                    allow_private_hosts=True, allow_insecure_http=True) as http:
        ctx = PullContext(pull_id="pull_0000000000000001", config=config(raw, api_url),
                          secret=KEY, http=http, out_dir=out_dir, parent=parent,
                          state=state or {}, progress=lambda message, counts: None,
                          deadline_passed=lambda: False)
        result = base.get("n8n").pull(ctx)
    files = {}
    for name in sorted(os.listdir(out_dir)):
        with open(os.path.join(out_dir, name), "rb") as fh:
            files[name] = fh.read()
    return result, files


# --- Config ------------------------------------------------------------------------------------

def test_the_config_lists_every_problem():
    problems = base.get("n8n").check_config({"workflow_id": "", "run": [], "success": {"f": 1},
                                             "version": "x", "slices": {}, "trajectory": True,
                                             "name": "n", "combinations": []})
    assert problems == [
        "base_url: a non-empty string is required", "workflow_id: a non-empty string is required",
        "result_node: a non-empty string is required", "case: a non-empty string is required",
        "run: a field name or a non-empty list of field names is required",
        'success: a field name or {"field": ..., "equals": ...} is required',
        "version: one of ('fingerprint', 'workflow_version') or {\"field\": ...}",
        "trajectory: needs input_node (the case attributes come from it)",
        "unknown keys: ['combinations', 'name', 'slices']"]
    assert base.get("n8n").check_config(config(TRAJECTORY)) == []
    assert base.get("n8n").check_config({**config(FLAT), "base_url": "ftp://x"}) == [
        "base_url: an http or https URL is required"]


def test_fields_and_never_kept():
    cfg = conn.config_of(config(FLAT))
    assert cfg.fields == ("case_id", "run_id", "repeat", "outcome", "failed_stage",
                          "agent_version", "doc_type", "pages")
    assert conn.config_of(config(TRAJECTORY)).never_kept == (
        "case_id", "run_id", "repeat", "truth_total", "success", "failed_stage", "trap")


def test_acquisition_fields_leave_out_what_only_derives():
    n = base.get("n8n")
    first = base.acquisition_hash(n, config(FLAT))
    same = {**config(FLAT), "success": {"field": "outcome", "equals": "done"},
            "stage": ["outcome", "failed_stage"]}
    assert base.acquisition_hash(n, same) == first
    assert base.acquisition_hash(n, {**config(FLAT), "base_url": "https://n8n.example.com/"}) \
        == first
    trajectory = base.acquisition_hash(n, config(TRAJECTORY))
    assert base.acquisition_hash(n, {**config(TRAJECTORY), "success": "ok"}) != trajectory
    assert base.acquisition_hash(n, {**config(TRAJECTORY), "version": "workflow_version"}) \
        == trajectory
    assert base.acquisition_hash(n, {**config(FLAT), "attributes": ["doc_type"]}) != first
    assert base.acquisition_hash(n, {**config(FLAT), "workflow_id": "W2"}) != first


def test_the_default_template_names_runs():
    text = base.get("n8n").default_template(config(FLAT), 'agent "x"')
    assert text.startswith('[dataset]\nid = "agent \\"x\\""\nadapter = "workflow_runs"\n')
    assert 'files = [{ path = "runs.jsonl" }]' in text


# --- Fingerprint, extraction and trajectories --------------------------------------------------

def test_the_fingerprint_ignores_cosmetic_edits():
    e = EXECUTIONS[0]["workflowData"]
    moved = json.loads(json.dumps(e))
    moved["nodes"][0]["position"] = [99, 99]
    moved["nodes"][1]["parameters"]["content"] = "other note"
    moved["name"], moved["settings"] = "renamed", {}
    assert conn.fingerprint(moved) == conn.fingerprint(e)
    changed = json.loads(json.dumps(e))
    changed["nodes"][0]["parameters"]["jsCode"] = "return 3"
    assert conn.fingerprint(changed) != conn.fingerprint(e)


def test_trajectories_leave_out_ids_outcomes_excluded_fields_and_long_text():
    cfg = conn.config_of(config(TRAJECTORY))
    path = conn.trajectory(next(e for e in EXECUTIONS if "Result" in
                                e["data"]["resultData"]["runData"]), cfg)
    text = json.dumps(path)
    for gone in ("123e4567-e89b", "0123456789abcdef0123", "call_ABCDEFGHIJ", "truth_total",
                 "case_id", "\"trap\"", "x" * 201, "startTime", "executionIndex"):
        assert gone not in text
    grade = next(s for s in path["steps"] if s["node"] == "Grade")
    assert not any(p.startswith(".data") for p in grade["fields"])      # outcome node output
    assert path["case_input"]["doc_type"] in ("scan", "text", "mail")
    assert path["case_input"]["note"].startswith("<text")


def test_extract_keeps_only_the_configured_fields():
    cfg = conn.config_of(config(FLAT))
    records, reason = conn.extract(EXECUTIONS[0], cfg)
    assert reason is None
    assert set(records[0]) == set(conn.RECORD_KEYS)
    assert set(records[0]["values"]) <= set(cfg.fields)


@pytest.mark.parametrize("label", sorted(CONFIGS))
def test_n1_same_extraction(label):
    cfg = conn.config_of(config(CONFIGS[label]))
    expected = golden(f"extract_{label}.json")
    assert len(expected) == len(EXECUTIONS)
    for e in EXECUTIONS:
        records, reason = conn.extract(e, cfg)
        assert [records, reason] == expected[e["id"]], e["id"]


# --- Pulls -------------------------------------------------------------------------------------

@pytest.mark.parametrize("label", sorted(CONFIGS))
def test_n2_same_run_records(tmp_path, label):
    with FakeApi() as api:
        n8n(api, EXECUTIONS, KEY, pending=["9001"])
        result, files = pull(api.url, CONFIGS[label], str(tmp_path / "out"))
    assert files["runs.jsonl"] == golden(f"runs_{label}.jsonl")
    skipped = {e: r[1] for e, r in golden(f"extract_{label}.json").items() if r[1]}
    assert result.state == {"skipped": skipped}
    assert result.stats == {"new": 72, "pending": 1, "skipped": len(skipped),
                            "records": files["executions.jsonl"].count(b"\n")}
    assert all(req.headers["x-n8n-api-key"] == KEY for req in api.requests)


def test_n3_same_merge_with_executions_pruned_in_between(tmp_path):
    expected = golden("merge.json")
    by_id = {e["id"]: e for e in EXECUTIONS}
    with FakeApi() as api:
        store = n8n(api, [by_id[i] for i in expected["first"]], KEY)
        first, files = pull(api.url, TRAJECTORY, str(tmp_path / "1"))
        store.clear()
        store.update({i: by_id[i] for i in expected["second"]})
        before = len(api.requests)
        second, merged = pull(api.url, TRAJECTORY, str(tmp_path / "2"),
                              parent=ParentFiles(files), state=first.state)
        fetched = {r.path.rsplit("/", 1)[-1] for r in api.requests[before:]
                   if r.path.count("/") == 4}
    assert fetched == set(expected["second"]) - set(expected["first"])     # only the new ones
    records = [json.loads(line) for line in merged["executions.jsonl"].splitlines()]
    assert records == expected["records"]
    assert second.state == {"skipped": expected["skipped"]}
    assert merged["executions.jsonl"] == b"".join(
        (json.dumps(r, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n")
        .encode() for r in expected["records"])


def test_n4_legacy_import(tmp_path):
    legacy = golden("legacy_snapshot.json")
    files, state = conn.from_legacy(legacy, config(TRAJECTORY))
    with FakeApi() as api:
        n8n(api, EXECUTIONS, KEY, pending=["9001"])
        _, pulled = pull(api.url, TRAJECTORY, str(tmp_path / "out"))
    assert files == pulled
    assert state == {"skipped": legacy["skipped"]}
    assert files["runs.jsonl"] == golden("runs_trajectory.jsonl")


def test_legacy_import_refuses_tampered_and_mismatched_files():
    legacy = golden("legacy_snapshot.json")
    tampered = json.loads(json.dumps(legacy))
    tampered["records"][0]["values"]["case_id"] = "other"
    with pytest.raises(ValueError, match="content hash"):
        conn.from_legacy(tampered, config(TRAJECTORY))
    with pytest.raises(ValueError, match="not an n8n-snapshot/1"):
        conn.from_legacy({**legacy, "format": "x"}, config(TRAJECTORY))
    with pytest.raises(ValueError, match="workflow 'W1'"):
        conn.from_legacy(legacy, {**config(TRAJECTORY), "workflow_id": "W2"})
    with pytest.raises(ValueError, match="without the fields"):
        conn.from_legacy(legacy, {**config(TRAJECTORY), "attributes": ["missing"]})
    with pytest.raises(ValueError, match="other exclusions"):
        conn.from_legacy(legacy, {**config(TRAJECTORY), "exclude_fields": ["truth_total"]})
    files, _ = conn.from_legacy(legacy, {**config(TRAJECTORY), "trajectory": False,
                                         "run": ["run_id"], "stage": []})
    first = json.loads(files["executions.jsonl"].splitlines()[0])
    assert "trajectory" not in first
    assert set(first["values"]) == {"case_id", "run_id", "success"}


def test_a_wrong_key_is_an_upstream_error(tmp_path):
    with FakeApi() as api:
        n8n(api, EXECUTIONS, "other")
        with pytest.raises(UpstreamError, match="HTTP 401"):
            pull(api.url, TRAJECTORY, str(tmp_path / "out"))
