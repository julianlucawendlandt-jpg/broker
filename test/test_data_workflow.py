"""The workflow-runs adapter (data.adapters.workflow) and step discovery (data.stepdiscovery):
run records, units and drops, the hypotheses, step patterns as learned sets, and a planted
step fault found
end to end on synthetic n8n executions, made run records by the n8n connector's extraction
(sources.n8n). No network."""
from __future__ import annotations

import json
import os
import re

import numpy as np
import pytest

from core import planner
from data import assemble, manifest, materialize, specs, stepdiscovery
from data.adapters import workflow
from data.contracts import IncompatibleFeatures, ManifestError, ReaderError
from data.features.presets import workflow as workflow_fs
from sources import n8n


def write_runs(folder, records, learned_sets=(), params="", annotation=""):
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "runs.jsonl"), "w", encoding="utf-8") as fh:
        fh.write("".join(json.dumps(r) + "\n" for r in records))
    features = ""
    if learned_sets:
        features = "[features]\nlearned_sets = [" + ", ".join(
            f'"{i}"' for i in learned_sets) + "]\n"
    path = os.path.join(folder, "manifest.toml")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(f'[dataset]\nid = "wf"\nadapter = "workflow_runs"\n{params}\n{features}\n'
                 f'{annotation}\n'
                 '[[replicates]]\nid = "runs"\nkind = "INDEPENDENT"\n'
                 'files = [{ path = "runs.jsonl" }]\n')
    return path


def build(path):
    return assemble.build(manifest.load(path))


# --- run records -------------------------------------------------------------------------------

@pytest.mark.parametrize("line, match", [
    ("{not json", "invalid JSON"),
    ('{"run": "a", "case": "c", "version": "v"}', "success"),
    ('{"run": "", "case": "c", "version": "v", "success": true}', "run"),
    ('{"run": "a", "case": "c", "version": "v", "success": true, "steps": [{"x": 1}]}', "steps"),
    ('{"run": "a", "case": "c", "version": "v", "success": true, "extra": 1}', "unknown keys"),
])
def test_bad_run_records_name_the_line(line, match):
    with pytest.raises(ReaderError, match=match) as err:
        workflow.parse_run(line, "runs.jsonl", 7)
    assert err.value.line == 7


def test_a_run_repeated_with_other_content_is_refused(tmp_path):
    a = {"run": "r1", "case": "c", "version": "v", "success": True}
    path = write_runs(str(tmp_path), [a, {**a, "success": False}])
    with pytest.raises(ReaderError, match="appears twice"):
        build(path)


def test_a_failure_without_a_stage_is_unspecified():
    run = workflow.parse_run('{"run": "a", "case": "c", "version": "v", "success": false}',
                             "f", 1)
    assert run.stage == "UNSPECIFIED"


# --- units, counts and hypotheses --------------------------------------------------------------

@pytest.fixture(scope="module")
def fixture_build(tmp_path_factory):
    return build(workflow.conformance_fixture(str(tmp_path_factory.mktemp("wf"))))


def test_units_are_runs_grouped_by_case(fixture_build):
    ds = fixture_build.dataset
    assert all(u.length == 2 and u.anchor == 0 for u in ds.units)
    assert all(u.group == u.id.split("/")[0] for u in ds.units)
    counts = ds.counts[("runs", "main")]
    assert all(int(c.sum()) == 1 for c in counts)
    drops = {d.reason for d in fixture_build.qc.drops}
    assert drops == {"USED_FOR_DISCOVERY"}


def test_hypotheses_of_attributes_version_and_patterns(fixture_build):
    ds = fixture_build.dataset
    assert set(ds.hypotheses) == {"case.language", "case.pages>15", "case.scanned", "version",
                                  "step.step: [Tool]"}
    language = ds.hypotheses["case.language"]
    assert language.kind == "CATEGORICAL" and language.levels == 2      # en is the reference
    assert all(v[0] == -1 for v in language.values)                     # nothing at success
    assert ds.hypotheses["version"].kind == "BINARY"
    assert set(ds.covariates) == {"outcome"}
    names = [h.name for h in fixture_build.catalog]
    assert names == sorted(ds.hypotheses)


def test_versions_select_runs(tmp_path):
    records = workflow.fixture_runs(n_cases=12)
    path = write_runs(str(tmp_path), records, params='[params]\nversions = ["v2"]\n')
    b = build(path)
    assert len(b.dataset.units) == 12 and "version" not in b.dataset.hypotheses
    assert {d.reason for d in b.qc.drops} == {"OTHER_VERSION"}


@pytest.mark.parametrize("values, expect", [
    ([True, False, True], ("case.a", "BINARY")),
    ([1, 5, 9, 2], ("case.a>3.5", "BINARY")),
    (["x", "y", "y"], ("case.a=x", "BINARY")),
    (["x", "y", "z", "z"], ("case.a", "CATEGORICAL")),
])
def test_attribute_kinds(values, expect):
    ids = [f"u{k}" for k in range(len(values))]
    found, why = workflow_fs.attribute_features("a", values, ids, 12)
    assert why is None and [(n, f.kind) for n, f in found.items()] == [expect]


@pytest.mark.parametrize("values, why", [
    ([1, None], "missing"), (["x", "x"], "constant"), ([str(k) for k in range(20)], "values")])
def test_attributes_left_out(values, why):
    found, reason = workflow_fs.attribute_features("a", values, [str(k) for k in values], 12)
    assert found == {} and why in reason


def test_catalog_needs_the_names():
    class Everything:
        def __contains__(self, name):
            return True
    assert workflow_fs.catalog({}, Everything()) == []
    assert [h.name for h in workflow_fs.catalog({}, {"outcome", "version", "case.a"})] == [
        "case.a", "version"]


def test_patterns_of_other_runs_are_refused(tmp_path):
    records = workflow.fixture_runs()
    found = workflow.fixture_learned_set({r["run"]: workflow.parse_run(json.dumps(r), "f", 1)
                                          for r in records})
    renamed = [{**r, "steps": [{**s, "step": "Calc" if s["step"] == "Tool" else s["step"]}
                               for s in r["steps"]]} for r in records]
    path = write_runs(str(tmp_path), renamed, learned_sets=[found.id])
    with pytest.raises(IncompatibleFeatures, match="encoded differently"):
        build(path)
    path = write_runs(str(tmp_path / "v"), records, learned_sets=[found.id],
                      params='[params]\nversions = ["v1"]\n')
    with pytest.raises(IncompatibleFeatures, match="versions"):
        build(path)


def test_the_patterns_annotation_is_refused(tmp_path):
    path = write_runs(str(tmp_path), workflow.fixture_runs(n_cases=4),
                      annotation='[annotation]\npatterns = "runs.jsonl"\n')
    with pytest.raises(ManifestError, match="import-patterns"):
        build(path)


def test_step_discovery_consumes_cases_and_the_build_drops_them(fixture_build):
    (only,) = fixture_build.exclusions.values()
    dropped = [d for d in fixture_build.qc.drops if d.reason == "USED_FOR_DISCOVERY"]
    assert only["dropped"] == len(dropped) > 0 and only["masked"] == 0


def test_the_defaults_make_valid_specs(fixture_build):
    built = specs.build(fixture_build.dataset, fixture_build.catalog,
                        materialize.build_defaults(fixture_build), {})
    s = built[0]
    assert (s.evidence, s.null, s.multiplicity) == ("GROUPS", "UNITS", "HOLM")


# --- n8n executions -> run records -> discovery -> verdicts --------------------------------------

CONFIG = {
    "base_url": "https://n8n.example.com", "workflow_id": "W1", "result_node": "Result",
    "input_node": "Case Input", "case": "case_id", "run": ["run_id", "repeat"],
    "success": "success", "stage": ["failed_stage"], "version": "fingerprint", "trajectory": True,
    "outcome_nodes": ["Grade", "Result"],
    "exclude_fields": ["truth_total", "success", "failed_stage", "trap", "u"],
}
WORKFLOW = {"nodes": [{"name": "Agent", "type": "x", "parameters": {}}], "connections": {}}


def agent_run(eid: int, case: int, repeat: int, g: np.random.Generator) -> dict:
    """One synthetic agent execution. Hard cases (a third) succeed 40 % of the time, others
    90 %. The agent calls `calculate` in half of the runs; 30 % of those calls return the amount
    without its cents (the planted fault), which costs 0.6 success. It calls `lookup` in 70 % of
    the runs of hard cases and 10 % of the others, with no effect (the control)."""
    hard = case % 3 == 0
    attrs = {"case_id": f"c{case:03d}", "run_id": "r1", "repeat": repeat,
             "doc_type": ("scan", "text", "mail")[case % 3], "lang": "de" if case % 2 else "en",
             "truth_total": 100.0 + case, "trap": "hard" if hard else "none"}
    path = [("Case Input", {"data": {"main": [[{"json": attrs}]]}})]
    truncated = False
    if g.random() < 0.5:
        amount = float(g.uniform(100, 999))
        truncated = bool(g.random() < 0.3)
        out = f"{int(amount)}" if truncated else f"{amount:.2f}"
        path.append(("calculate", {
            "inputOverride": {"ai_tool": [[{"json": {"expression": f"{amount:.2f}*1"}}]]},
            "data": {"ai_tool": [[{"json": {"response": out}}]]},
            "metadata": {"toolName": "calculate"}}))
    if g.random() < (0.7 if hard else 0.1):
        path.append(("lookup", {"data": {"ai_tool": [[{"json": {"response": "30 days net"}}]]},
                                "metadata": {"toolName": "lookup"}}))
    ok = bool(g.random() < max((0.4 if hard else 0.9) - (0.6 if truncated else 0.0), 0.02))
    path.append(("Grade", {"data": {"main": [[{"json": {"success": ok}}]]}}))
    path.append(("Result", {"data": {"main": [[{"json": {
        **attrs, "success": ok, "failed_stage": "" if ok else "wrong_answer"}}]]}}))
    run_data: dict = {}
    for index, (node, entry) in enumerate(path):
        run_data.setdefault(node, []).append({**entry, "executionIndex": index,
                                              "executionStatus": "success"})
    return {"id": str(eid), "status": "success", "startedAt": f"2026-11-23T10:00:{eid:05d}",
            "workflowVersionId": "v1", "workflowData": WORKFLOW,
            "data": {"resultData": {"runData": run_data}}}


# the calculate tool's response as a whole number (shape 999, not 999.99)
TRUNCATED = re.compile(r"^step\.tool_out\.response: \[(N/A > )*999( > N/A)*\]$")


@pytest.fixture(scope="module")
def agent_folder(tmp_path_factory):
    """(manifest path, run records, patterns document) of 720 synthetic executions, extracted
    and turned into run records as an n8n pull does, the patterns discovered on runs.jsonl."""
    cfg = n8n.config_of(CONFIG)
    g = np.random.default_rng(7)
    executions = [agent_run(1000 + 3 * c + r, c, r + 1, g) for c in range(240) for r in range(3)]
    records = []
    for execution in executions:
        extracted, skipped = n8n.extract(execution, cfg)
        assert skipped is None, skipped
        records += extracted
    records = n8n.order(records)
    folder = str(tmp_path_factory.mktemp("agent"))
    with open(os.path.join(folder, "runs.jsonl"), "wb") as fh:
        fh.write(n8n.runs_bytes(records, cfg))
    path = os.path.join(folder, "manifest.toml")
    head = '[dataset]\nid = "agent"\nadapter = "workflow_runs"\n\n'
    tail = ('[[replicates]]\nid = "runs"\nkind = "INDEPENDENT"\n'
            'files = [{ path = "runs.jsonl" }]\n')
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(head + tail)
    found = stepdiscovery.discover(assemble.load(manifest.load(path)),
                                   stepdiscovery.StepDiscoverySpec(max_patterns=8))
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(head + f'[features]\nlearned_sets = ["{found.id}"]\n\n' + tail)
    return path, [n8n.run_record(r, cfg) for r in records], found.data


def test_n8n_records_become_runs(agent_folder):
    _, found, _ = agent_folder
    first = found[0]
    assert first["run"] == "1000/0" and first["case"] == "c000"
    assert first["attributes"]["doc_type"] == "scan" and "truth_total" not in first["attributes"]
    assert first["steps"][0]["step"] == "Case Input"
    fields = {p for s in first["steps"] for p in s["fields"]}
    assert not any(p.startswith(("data.", ".")) for p in fields)        # wrapping removed


def test_discovery_finds_the_truncated_amount(agent_folder):
    _, _, doc = agent_folder
    names = [p["name"] for p in doc["features"]]
    assert any(TRUNCATED.search(n) for n in names), names
    assert doc["consumption"]["n"] > 0 and doc["scorer"]["versions"] == []
    assert (doc["exclusion"], doc["consumption"]["key"]) == ("DROP", "meta:case")


@pytest.mark.slow
def test_the_fault_is_recoverable_and_the_control_is_not(agent_folder):
    path, _, doc = agent_folder
    b = build(path)
    fault = next(p["name"] for p in doc["features"] if TRUNCATED.search(p["name"]))
    hard = "case.doc_type"                      # scan = the hard cases: a property of the case
    control = "step.step: [lookup]"             # follows the hard cases, no effect of its own
    assert control in {p["name"] for p in doc["features"]}
    built = specs.build(b.dataset, b.catalog, materialize.build_defaults(b),
                        {"hypotheses": [fault, hard, control], "n_perm": 99, "n_boot": 100,
                         "n_sim": 20})
    verdicts = {}
    for s in built:
        rs = planner.run(b.dataset, s)
        verdicts.update({h: o.value for (task, h), o in rs.outcomes.items() if task == "T10"})
    assert verdicts[fault].label == "RECOVERABLE"
    assert verdicts[control].label != "RECOVERABLE"
    assert verdicts[control].evidence["null_scheme"] == "UNITS_WITHIN_GROUPS"
    assert verdicts[hard].label == "RECOVERABLE"
    assert verdicts[hard].evidence["null_scheme"] == "GROUPS"


def test_a_reused_case_id_is_split_into_groups(tmp_path):
    def run(rid, case, hard):
        return {"run": rid, "case": case, "version": "v", "success": True,
                "attributes": {"hard": hard}}
    found = {r["run"]: workflow.parse_run(json.dumps(r), "f", 1)
             for r in [run("a", "c1", True), run("b", "c1", False), run("c", "c2", True),
                       run("d", "c2", True)]}
    group = workflow.groups(found, sorted(found))
    assert group["c"] == group["d"] == "c2"
    assert group["a"] != group["b"] and group["a"].startswith("c1~")
