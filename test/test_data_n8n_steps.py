"""Step discovery on n8n runs (src/data/n8n: trajectory, encode, discover; DiscoveryData strands):
what a trajectory keeps and leaves out, the strand encoding, and discovery plus confirmation of a
planted step pattern on synthetic agent runs. No network."""
from __future__ import annotations

import json

import numpy as np
import pytest

from data.adapters.utils.discovery import DiscoveryData, Strand
from data.discovery.patterns import parts_of
from data.n8n import discover, encode, fetch, mapping, trajectory
from evalcore.run import analyse
from evalcore.types import EvalSpec

MAPPING = {
    "name": "agent", "workflow_id": "W1", "result_node": "Result", "input_node": "Case Input",
    "case": "case_id", "run": ["run_id", "repeat"], "success": "success",
    "stage": "failed_stage", "version": "fingerprint", "trajectory": True,
    "outcome_nodes": ["Grade", "Result"],
    "exclude_fields": ["truth_total", "success", "failed_stage", "trap", "u"],
}
WORKFLOW = {"nodes": [{"name": "Agent", "type": "x", "parameters": {}}], "connections": {}}


def agent_run(eid: int, case: int, repeat: int, g: np.random.Generator) -> dict:
    """One synthetic agent run. Hard cases (a third) succeed 40 % of the time, others 90 %.
    The agent calls `calculate` in half of the runs; 30 % of those calls return the amount
    without its cents (the planted fault), which costs 0.6 success. It calls `lookup` in 70 % of
    the runs of hard cases and 10 % of the others, with no effect (the control)."""
    hard = case % 3 == 0
    attrs = {"case_id": f"c{case:03d}", "run_id": "r1", "repeat": repeat,
             "doc_type": ("scan", "text", "mail")[case % 3], "lang": "de" if case % 2 else "en",
             "truth_total": 100.0 + case, "trap": "hard" if hard else "none"}
    steps = [("Case Input", {"data": {"main": [[{"json": attrs}]]}})]
    steps.append(("Config", {"data": {"main": [[{"json": {
        **attrs, "u": {"api": float(g.random())}, "ready": True}}]]}}))
    truncated = False
    if g.random() < 0.5:
        amount = float(g.uniform(100, 999))
        truncated = bool(g.random() < 0.3)
        out = f"{int(amount)}" if truncated else f"{amount:.2f}"
        call_id = f"call_{g.integers(10**12, 10**13)}"
        steps.append(("calculate", {
            "inputOverride": {"ai_tool": [[{"json": {"expression": f"{amount:.2f}*1"}}]]},
            "data": {"ai_tool": [[{"json": {"response": out}}]]},
            "metadata": {"toolName": "calculate", "callId": call_id}}))
    if g.random() < (0.7 if hard else 0.1):
        steps.append(("lookup", {"data": {"ai_tool": [[{"json": {"response": "30 days net"}}]]},
                                 "metadata": {"toolName": "lookup"}}))
    p = (0.4 if hard else 0.9) - (0.6 if truncated else 0.0)
    ok = bool(g.random() < max(p, 0.02))
    steps.append(("Agent", {"data": {"main": [[{"json": {"output": "word " * 60}}]]},
                            "parentExecution": {"executionId": "123"}}))
    steps.append(("Grade", {"data": {"main": [[{"json": {"success": ok, "extracted": 1}}]]}}))
    steps.append(("Result", {"data": {"main": [[{"json": {
        **attrs, "success": ok, "failed_stage": "" if ok else "wrong_answer"}}]]}}))
    run_data: dict = {}
    for index, (node, entry) in enumerate(steps):
        run_data.setdefault(node, []).append({
            **entry, "executionIndex": index, "startTime": 1795437701270 + index,
            "executionTime": int(g.integers(1, 50)), "executionStatus": "success"})
    return {"id": str(eid), "status": "success", "startedAt": f"2026-11-23T10:00:{eid:05d}",
            "workflowVersionId": "v1", "workflowData": WORKFLOW,
            "data": {"resultData": {"runData": run_data}}}


class FakeClient:
    def __init__(self, executions):
        self.store = {e["id"]: e for e in executions}

    def executions(self, workflow_id):
        yield from ({"id": e["id"], "status": "success"} for e in self.store.values())

    def execution(self, eid):
        return self.store[eid]


@pytest.fixture(scope="module")
def m():
    return mapping.parse(MAPPING)


@pytest.fixture(scope="module")
def snapshot(tmp_path_factory, m):
    g = np.random.default_rng(7)
    runs = [agent_run(1000 + 3 * c + r, c, r + 1, g) for c in range(240) for r in range(3)]
    path = str(tmp_path_factory.mktemp("n8n") / "s.json")
    fetch.pull(FakeClient(runs), m, path)
    return fetch.load(path)


# --- trajectories ------------------------------------------------------------------------------

def test_mapping_needs_an_input_node_for_trajectories():
    with pytest.raises(mapping.MappingError, match="needs input_node"):
        mapping.parse({**MAPPING, "input_node": None})


def test_trajectory_leaves_out_ids_outcomes_and_excluded_fields(m):
    run = agent_run(1, 3, 1, np.random.default_rng(0))
    t = trajectory.extract(run, m.never_kept, m.outcome_nodes, m.input_node)
    text = json.dumps(t)
    for gone in ("call_", "startTime", "executionIndex", "parentExecution", "truth_total",
                 '"trap"', "c003", "run_id", '"u.', ".u.api", "extracted"):
        assert gone not in text, gone
    assert [s["node"] for s in t["steps"]][:2] == ["Case Input", "Config"]
    grade = next(s for s in t["steps"] if s["node"] == "Grade")
    assert not any(p.startswith(".data") for p in grade["fields"])      # outcome node: no data
    agent = next(s for s in t["steps"] if s["node"] == "Agent")
    assert agent["fields"][".data.main[][].json.output"] == "<text Lt>"   # long text reduced
    assert t["case_input"] == {"doc_type": "scan", "lang": "de"}


def test_trajectory_snapshot_refuses_other_exclusions(tmp_path, m):
    path = str(tmp_path / "s.json")
    fetch.pull(FakeClient([agent_run(1, 1, 1, np.random.default_rng(0))]), m, path)
    other = mapping.parse({**MAPPING, "exclude_fields": ["truth_total"]})
    with pytest.raises(Exception, match="other exclusions"):
        fetch.pull(FakeClient([]), other, path)


# --- encoding ----------------------------------------------------------------------------------

def test_encoding_levels_merges_and_drops(snapshot):
    enc = encode.encode([r["trajectory"] for r in snapshot["records"]])
    s = enc.strands
    assert "node" in s and set(s["node"].legend.values()) >= {"calculate", "lookup", "Agent"}
    out = s["data.ai_tool[][].json.response"]
    assert out.level == "shape" and {"999", "999.99", "99 a a", "N/A"} <= set(
        out.legend.values())
    # metadata.toolName says exactly what the node strand says at tool steps, but differs at
    # the other steps (N/A), so it is not one to one with "node" and stays; the tool input's
    # expression is unique per call and falls to its shape
    assert s["inputOverride.ai_tool[][].json.expression"].level in ("shape", "form")
    assert "data.main[][].json.doc_type" in enc.info["dropped_case_input_copies"]
    assert enc.info["dropped_constant"] >= 1          # executionStatus
    for code in s.values():
        assert len(code.alphabet) <= 32
        assert [len(q) for q in code.sequences] == list(enc.lengths)


def test_encoding_merges_one_to_one_duplicates():
    def run(tool, x):
        return {"steps": [{"node": "A", "fields": {".x": x}},
                          {"node": tool, "fields": {".name": tool, ".alias": tool.upper()}}],
                "case_input": {}}
    enc = encode.encode([run("calc", 1), run("fx", 2), run("calc", 2)])
    assert set(enc.strands) == {"node", "x"}
    assert set(enc.strands["node"].aliases) == {"alias", "name"}
    assert enc.info["merged_duplicates"] == 2


# --- DiscoveryData strands ---------------------------------------------------------------------

def test_discovery_data_strands_are_aligned_and_taken_together():
    a = Strand(sequences=("AB", "BA.", "A"), alphabet=".AB")
    with pytest.raises(ValueError, match="not aligned"):
        DiscoveryData(unit_keys=["u1", "u2", "u3"], sequences=("XY", "XYZ", "XX"),
                      alphabet="XYZ", counts=None, bin_labels=(), replicate_ids=(),
                      strands={"a": a})
    good = DiscoveryData(unit_keys=["u1", "u2", "u3"], sequences=("XY", "XYZ", "X"),
                         alphabet="XYZ", counts=np.ones((1, 3, 2)), bin_labels=("s", "f"),
                         replicate_ids=("r",), strands={"a": a}, groups=["c1", "c1", "c2"])
    one = good.strand("a")
    assert one.sequences == a.sequences and one.alphabet == ".AB"
    taken = good.take(np.array([2, 0]))
    assert taken.strands["a"].sequences == ("A", "AB")
    assert taken.groups.tolist() == ["c2", "c1"]


def test_parts_of_keeps_a_groups_units_in_one_fold():
    n = 200
    data = DiscoveryData(unit_keys=[f"run{k}" for k in range(n)], sequences=("A",) * n,
                         alphabet="A", counts=np.ones((1, n, 2), dtype=np.int64),
                         bin_labels=("s", "f"), replicate_ids=("r",),
                         groups=[f"case{k // 3}" for k in range(n)])
    parts, cross = parts_of(data)
    assert not cross
    in_first = parts[0].sum(axis=1) > 0
    for c in range(n // 3):
        assert len(set(in_first[3 * c:3 * c + 3].tolist())) == 1


# --- discovery and confirmation ----------------------------------------------------------------

def test_discover_finds_and_confirms_the_planted_step_pattern(snapshot, m):
    data, info = discover.run(snapshot, m, discover.DiscoverSpec(max_features=8, seed=1))
    assert info["cases"]["discovery"] + info["cases"]["confirmation"] == 240
    assert set(data.cases).isdisjoint(
        {r["values"]["case_id"] for r in snapshot["records"]
         if discover.in_discovery(r["values"]["case_id"], 0.5, 1)})
    labels = {k: f["label"] for k, f in info["features"].items() if k in data.features}
    truncated = [k for k, text in labels.items()
                 if text.startswith("tool_out.response") and "999.99" not in text
                 and ("999]" in text or "999 >" in text)]
    assert truncated, labels
    report = analyse(data, EvalSpec(hypotheses=tuple(data.features), n_perm=300, n_boot=100,
                                    n_sim=40, seed=2))
    verdicts = {f.slice: f.verdict for f in report.findings}
    assert any(verdicts[k].label == "RECOVERABLE" and "FAILS_MORE" in verdicts[k].modifiers
               for k in truncated)
    lookup = [k for k, text in labels.items() if text.startswith("node:")
              and text.endswith("[lookup]")]
    for k in lookup:                                   # the control is never confirmed
        assert verdicts[k].label != "RECOVERABLE", (labels[k], verdicts[k])
