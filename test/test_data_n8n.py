"""The n8n connector (src/data/n8n): mapping, fingerprint, extraction, snapshot pulls with a
fake API, the build into EvalData and the command line. No network."""
from __future__ import annotations

import json
import os

import pytest

from data.contracts import DataError
from data.n8n import __main__ as cli
from data.n8n import build, fetch, mapping

MAPPING = {
    "name": "t", "workflow_id": "W1", "result_node": "Result", "input_node": "Case Input",
    "case": "case_id", "run": ["run_id", "repeat"], "success": "success",
    "stage": "failed_stage", "version": "fingerprint",
    "slices": {"doc_type": "categorical", "lang": "categorical", "hard": "boolean",
               "pages": {"above": [20]}},
    "combinations": [["doc_type=scan", "pages>20"]],
}
WORKFLOW = {"name": "agent", "settings": {"x": 1}, "connections": {"A": {"main": [[]]}},
            "nodes": [{"name": "A", "id": "1", "type": "n8n-nodes-base.code",
                       "parameters": {"jsCode": "return 1"}, "position": [0, 0]},
                      {"name": "Note", "id": "2", "type": "n8n-nodes-base.stickyNote",
                       "parameters": {"content": "hello"}, "position": [5, 5]}]}


def execution(eid: int, case: int, ok: bool, *, status: str = "success", code: str = "return 1",
              result: bool = True, run: str = "r1", repeat: int = 1) -> dict:
    wf = json.loads(json.dumps(WORKFLOW))
    wf["nodes"][0]["parameters"]["jsCode"] = code
    attrs = {"case_id": f"c{case:03d}", "run_id": run, "repeat": repeat,
             "doc_type": ("scan", "text", "mail")[case % 3], "lang": "de" if case % 4 else "en",
             "hard": case % 5 == 0, "pages": 30 if case % 6 == 0 else 2,
             "snippet": "SECRET TEXT"}
    run_data = {"Case Input": [{"data": {"main": [[{"json": attrs}]]}}]}
    if result:
        out = {**attrs, "success": ok, "failed_stage": "" if ok else "llm", "llm_answer": "42"}
        run_data["Result"] = [{"data": {"main": [[{"json": out}]]}}]
    return {"id": str(eid), "status": status, "startedAt": f"2026-11-23T10:{eid // 60:02d}:"
            f"{eid % 60:02d}.000Z", "workflowVersionId": f"ver{code[-1]}xxxxxxxx",
            "workflowData": wf, "data": {"resultData": {"runData": run_data}}}


class FakeClient:
    def __init__(self, executions: list[dict], pending: int = 0):
        self.store = {e["id"]: e for e in executions}
        self.pending = pending
        self.fetched: list[str] = []

    def executions(self, workflow_id):
        assert workflow_id == "W1"
        yield from ({"id": e["id"], "status": e["status"]} for e in self.store.values())
        yield from ({"id": str(9000 + i), "status": "running"} for i in range(self.pending))

    def execution(self, eid):
        self.fetched.append(eid)
        return self.store[eid]


@pytest.fixture
def m():
    return mapping.parse(MAPPING)


def test_mapping_lists_every_problem():
    with pytest.raises(mapping.MappingError) as err:
        mapping.parse({"name": "", "run": [], "success": {"field": "x"}, "version": "git",
                       "slices": {"a": "numeric"}, "combinations": [["one"]], "extra": 1})
    text = str(err.value)
    for part in ("name", "workflow_id", "result_node", "case", "run", "success", "version",
                 "slices.a", "combinations", "unknown keys"):
        assert part in text


def test_mapping_fields(m):
    assert m.fields == ("case_id", "run_id", "repeat", "success", "failed_stage", "doc_type",
                        "lang", "hard", "pages")


def test_fingerprint_ignores_cosmetic_edits():
    base = fetch.fingerprint(WORKFLOW)
    moved = json.loads(json.dumps(WORKFLOW))
    moved["nodes"][0]["position"] = [100, 100]
    moved["nodes"][1]["parameters"]["content"] = "edited note"
    moved["name"] = "renamed"
    moved["nodes"][0]["rewireOutputLogTo"] = "ai_tool"     # set by n8n when a tool was called
    assert fetch.fingerprint(moved) == base
    changed = json.loads(json.dumps(WORKFLOW))
    changed["nodes"][0]["parameters"]["jsCode"] = "return 2"
    assert fetch.fingerprint(changed) != base


def test_extract_keeps_only_mapped_fields(m):
    (rec,), reason = fetch.extract(execution(1, 1, True), m)
    assert reason is None
    assert rec["from_node"] == "Result"
    assert set(rec["values"]) == set(m.fields)
    assert "SECRET TEXT" not in json.dumps(rec)
    assert "return 1" not in json.dumps(rec)


def test_extract_falls_back_to_the_input_node(m):
    (rec,), _ = fetch.extract(execution(2, 2, False, status="error", result=False), m)
    assert rec["from_node"] == "Case Input"
    assert rec["status"] == "error"
    broken = execution(3, 3, False, status="error", result=False)
    broken["data"]["resultData"]["runData"] = {}
    assert fetch.extract(broken, m)[0] == []


def test_pull_merges_and_skips_pending(tmp_path, m):
    path = str(tmp_path / "snap.json")
    client = FakeClient([execution(i, i, i % 2 == 0) for i in range(1, 6)], pending=2)
    assert fetch.pull(client, m, path) == {"new": 5, "pending": 2, "skipped": 0, "records": 5}
    client.store.update({"6": execution(6, 6, True)})
    client.fetched.clear()
    assert fetch.pull(client, m, path)["new"] == 1
    assert client.fetched == ["6"]
    snap = fetch.load(path)
    assert [r["execution"] for r in snap["records"]] == ["1", "2", "3", "4", "5", "6"]


def test_snapshot_tamper_is_detected(tmp_path, m):
    path = str(tmp_path / "snap.json")
    fetch.pull(FakeClient([execution(1, 1, True)]), m, path)
    with open(path, encoding="utf-8") as f:
        snap = json.load(f)
    snap["records"][0]["values"]["success"] = False
    with open(path, "w", encoding="utf-8") as f:
        json.dump(snap, f)
    with pytest.raises(DataError, match="content hash"):
        fetch.load(path)


def snapshot(m, executions):
    records = []
    for e in executions:
        records += fetch.extract(e, m)[0]
    return {"workflow_id": "W1", "fields": list(m.fields), "records": records,
            "skipped": {}, "content_hash": fetch.records_hash(records)}


def test_build_slices_versions_and_outcomes(m):
    runs = [execution(i, i % 24, i % 3 != 0, code="return 1") for i in range(24)]
    runs += [execution(100 + i, i, True, code="return 2", run="r2") for i in range(24)]
    runs.append(execution(200, 5, False, status="error", result=False, code="return 2",
                          run="r2", repeat=2))
    data, info = build.build(snapshot(m, runs), m)
    assert len(data.versions) == 2 and all(v.startswith("fp-") for v in data.versions)
    assert set(data.slices) == {"doc_type=mail", "doc_type=scan", "doc_type=text", "lang=en",
                                "hard", "pages>20", "doc_type=scan & pages>20"}
    assert "lang=de" not in data.slices        # two levels: only the rarer one
    errors = data.stage == "EXECUTION_ERROR"
    assert errors.sum() == 1 and not data.success[errors].any()
    assert info["records"] == 49 and info["cases"] == 24
    assert data.run[-1] == "r2/2"


def test_build_drops_incomplete_cases_and_constant_slices(m):
    runs = [execution(i, i, True) for i in range(12)]
    del runs[0]["data"]["resultData"]["runData"]["Result"][0]["data"]["main"][0][0]["json"][
        "lang"]
    del runs[0]["data"]["resultData"]["runData"]["Case Input"][0]["data"]["main"][0][0]["json"][
        "lang"]
    data, info = build.build(snapshot(m, runs), m)
    assert info["dropped_cases"]["missing_attribute"] == ["c000"]
    assert "c000" not in data.cases


def test_build_version_modes():
    runs = [execution(i, i, True, code="return 1") for i in range(3)]
    for mode, prefix in (("workflow_version", "ver1"), ({"field": "run_id"}, "r1")):
        m = mapping.parse({**MAPPING, "version": mode, "combinations": []})
        data, _ = build.build(snapshot(m, runs), m)
        assert data.versions[0].startswith(prefix)


def test_cli_analyse_end_to_end(tmp_path, m):
    runs = [execution(i * 100 + c, c, (c + i) % 7 != 0, code=f"return {1 + i // 2}",
                      run=f"r{i}") for i in range(4) for c in range(60)]
    snap_path, map_path = str(tmp_path / "s.json"), str(tmp_path / "m.json")
    fetch.write(snap_path, {"format": fetch.FORMAT, **snapshot(m, runs)})
    with open(map_path, "w", encoding="utf-8") as f:
        json.dump(MAPPING, f)
    out = str(tmp_path / "out")
    code = cli.main(["analyse", "--mapping", map_path, "--snapshot", snap_path, "--out", out,
                     "--n-perm", "100", "--n-boot", "50", "--n-sim", "20", "--hypotheses",
                     "hard,lang=en"])
    assert code == 0
    assert sorted(os.listdir(out)) == ["comparisons.tsv", "findings.tsv", "report.json",
                                       "slice_rates.tsv", "summaries.tsv", "summary.md"]
    with open(os.path.join(out, "report.json"), encoding="utf-8") as f:
        report = json.load(f)
    assert len(report["summaries"]) == 2
    assert {c["scope"] for c in report["comparisons"]} == {"*", "hard", "lang=en"}
    assert cli.main(["analyse", "--mapping", map_path, "--snapshot", snap_path, "--out", out,
                     "--hypotheses", "nope"]) == 2
