"""Service: runs, events, results and cancellation (RN).

RN-01 to RN-03, RN-05 and RN-06 share one TinyRibo run through the API (inline executor) and one
through `data.pipeline.run`.
"""
from __future__ import annotations

import json
import math
import threading

import pytest

import data_inputs as di
import service_helpers as sh
from core import planner
from core.types import TaskOutcome, Verdict
from data import export, pipeline
from service import convert, runner
from service_helpers import API, problem

TABLES = [*export.SCHEMAS, "qc_units", "qc_reads"]


def _start(c, dataset_id, **settings):
    r = c.post(f"{API}/runs", json={"dataset": dataset_id, "settings": settings})
    assert r.status_code == 202, r.text
    return r.json()


def _dataset(c, folder):
    r = sh.register(c, di.tiny_ribo(folder))
    assert r.status_code == 201, r.text
    return r.json()["id"]


@pytest.fixture(scope="module")
def tiny_run(tmp_path_factory):
    """(client, created run, finished run, the pipeline's tables as {name: (header, rows)},
    the pipeline's output folder)."""
    root = tmp_path_factory.mktemp("tiny_run")
    out = root / "pipeline"
    pipeline.run(di.tiny_ribo(str(root / "data")), str(out))
    with sh.client(str(root / "data_root")) as c:
        created = _start(c, _dataset(c, str(root / "data")))
        finished = sh.wait(c, created["id"])
        yield c, created, finished, export.read(str(out)), out


def test_rn01_tables_equal_the_pipeline(tiny_run):
    c, created, finished, expected, _ = tiny_run
    assert (created["status"], created["progress"]["tasks_total"]) == ("QUEUED", 18)
    assert created["started_at"] is None and created["id"].startswith("run_")
    assert finished["status"] == "SUCCEEDED", finished["error"]
    assert finished["progress"] == {"specs_total": 1, "specs_done": 1, "tasks_total": 18,
                                    "tasks_done": 18, "current": None}
    assert finished["settings"]["n_perm"] == 3 and len(finished["spec_ids"]) == 1
    infos = c.get(f"{API}/runs/{created['id']}/tables").json()
    assert [i["name"] for i in infos] == TABLES
    for info in infos:
        header, rows = expected[info["name"]]
        page = c.get(f"{API}/runs/{created['id']}/tables/{info['name']}",
                     params={"limit": 5000}).json()
        assert (tuple(info["columns"]), info["n_rows"]) == (header, len(rows))
        assert tuple(page["columns"]) == header
        assert [tuple(r) for r in page["rows"]] == rows, info["name"]
        assert (page["offset"], page["limit"], page["total"]) == (0, 5000, len(rows))


def test_rn02_event_stream(tiny_run):
    c, created, _, _, _ = tiny_run
    url = f"{API}/runs/{created['id']}/events"
    r = c.get(url)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = sh.parse_sse(r.text)
    ids = [i for i, _, _ in events]
    assert ids == list(range(1, len(events) + 1))
    names = [name for _, name, _ in events]
    assert [json.loads(d) for _, n, d in events if n == "run.status"] == [
        {"status": s} for s in ("QUEUED", "RUNNING", "SUCCEEDED")]
    assert names[:2] == ["run.status", "run.status"] and names[-1] == "run.status"
    assert names.count("task.finished") == 18 and names.count("spec.finished") == 1
    first = json.loads(events[2][2])
    assert first == {"spec_id": created["spec_ids"][0], "task": "T1", "hypothesis": None,
                     "status": "RAN", "reason": None}
    resumed = sh.parse_sse(c.get(url, headers={"Last-Event-ID": "5"}).text)
    assert resumed == events[5:]
    assert c.get(url, headers={"Last-Event-ID": str(len(events))}).text == ""


def test_rn02_resume_with_after(tiny_run):
    c, created, _, _, _ = tiny_run
    url = f"{API}/runs/{created['id']}/events"
    events = sh.parse_sse(c.get(url).text)
    assert sh.parse_sse(c.get(url, params={"after": 5}).text) == events[5:]
    both = c.get(url, params={"after": 3}, headers={"Last-Event-ID": "7"})
    assert sh.parse_sse(both.text) == events[7:]
    both = c.get(url, params={"after": 7}, headers={"Last-Event-ID": "3"})
    assert sh.parse_sse(both.text) == events[7:]
    problem(c.get(url, params={"after": -1}), 422, "REQUEST_INVALID")


def test_rn03_table_pages(tiny_run):
    c, created, _, expected, _ = tiny_run
    url = f"{API}/runs/{created['id']}/tables"
    full = expected["transfer"][1]
    page = c.get(f"{url}/transfer", params={"offset": 2, "limit": 3}).json()
    assert [tuple(r) for r in page["rows"]] == full[2:5]
    assert (page["offset"], page["limit"], page["total"]) == (2, 3, len(full))
    assert c.get(f"{url}/transfer").json()["limit"] == 500
    problem(c.get(f"{url}/nope"), 404, "NOT_FOUND")
    problem(c.get(f"{url}/nope.tsv"), 404, "NOT_FOUND")
    problem(c.get(f"{url}/plan_summary"), 404, "NOT_FOUND")      # a plan table, not a run's
    problem(c.get(f"{url}/transfer", params={"limit": 0}), 422, "REQUEST_INVALID")
    problem(c.get(f"{url}/transfer", params={"limit": 5001}), 422, "REQUEST_INVALID")
    problem(c.get(f"{url}/transfer", params={"offset": -1}), 422, "REQUEST_INVALID")
    problem(c.get(f"{API}/runs/run_000000000000/tables"), 404, "NOT_FOUND")


def test_rn05_tsv_download_is_the_pipeline_file(tiny_run):
    c, created, _, _, out = tiny_run
    for name in TABLES:
        r = c.get(f"{API}/runs/{created['id']}/tables/{name}.tsv")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/tab-separated-values")
        assert r.content == (out / f"{name}.tsv").read_bytes(), name


def test_rn05_record(tiny_run):
    c, created, _, _, out = tiny_run
    record = c.get(f"{API}/runs/{created['id']}/record").json()
    written = json.loads((out / "run.json").read_text(encoding="utf-8"))
    snapshot = c.get(f"{API}/datasets/{created['dataset']}").json()["snapshot"]
    assert record.pop("snapshot") == {"id": snapshot["id"], "origin": "UPLOAD"}
    assert record == written            # the service adds only where its files came from


def test_rn06_verdicts(tiny_run):
    c, created, _, expected, _ = tiny_run
    verdicts = c.get(f"{API}/runs/{created['id']}/verdicts").json()
    assert [v["hypothesis"] for v in verdicts] == ["AUG", "SW"]
    labels = ("RECOVERABLE", "UNDERPOWERED", "ABSENT_AT_ADEQUATE_POWER", "NON_IDENTIFIABLE",
              "NOT_EVALUATED")
    rows = expected["verdicts"][1]
    for v, row in zip(verdicts, rows, strict=True):
        assert v["spec_id"] == created["spec_ids"][0] and v["label"] in labels
        assert v["modifiers"] == sorted(v["modifiers"])
        assert (v["hypothesis"], v["label"], ";".join(v["modifiers"])) == (row[2], row[3],
                                                                           row[5])


def test_rn06_non_finite_evidence():
    v = Verdict(label="UNDERPOWERED", reason=None,
                modifiers=frozenset({"TRANSFER_IMPRECISE", "POWER_UNKNOWN"}),
                evidence={"g_rw": -math.inf, "ci_rw": (math.nan, 0.5), "p": 0.5, "power": None,
                          "power_source": "NONE", "beta": math.inf})
    out = convert.verdict("s", TaskOutcome("T10", "AUG", "RAN", v)).model_dump(mode="json")
    assert out["evidence"] == {"g_rw": "-Infinity", "ci_rw": ["NaN", 0.5], "p": 0.5,
                               "power": None, "power_source": "NONE", "beta": "Infinity"}
    assert out["modifiers"] == ["POWER_UNKNOWN", "TRANSFER_IMPRECISE"]


def test_rn07_failure(tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("planner broke")

    monkeypatch.setattr(planner, "run", broken)
    with sh.client(str(tmp_path / "data_root")) as c:
        run = sh.wait(c, _start(c, _dataset(c, str(tmp_path / "data")))["id"])
        assert run["status"] == "FAILED"
        assert run["error"]["code"] == "INTERNAL" and run["error"]["status"] == 500
        assert run["error"]["detail"] == "RuntimeError: planner broke"
        events = sh.parse_sse(c.get(f"{API}/runs/{run['id']}/events").text)
        assert [(n, json.loads(d)) for _, n, d in events[-2:]] == [
            ("run.error", run["error"]), ("run.status", {"status": "FAILED"})]
        problem(c.get(f"{API}/runs/{run['id']}/verdicts"), 409, "RUN_NOT_FINISHED")
        problem(c.post(f"{API}/runs/{run['id']}/cancel"), 409, "CONFLICT")


@pytest.fixture
def gated(tmp_path):
    """(client, dataset id, gate): every job waits until the gate is set."""
    gate = threading.Event()

    def blocked(ds, specs, emit):
        assert gate.wait(60), "gate never opened"
        return runner.run_specs(ds, specs, emit)

    with sh.client(str(tmp_path / "data_root"), job_target=blocked) as c:
        yield c, _dataset(c, str(tmp_path / "data")), gate
        gate.set()


def test_rn04_results_before_success(gated):
    c, dataset_id, gate = gated
    first = _start(c, dataset_id)
    second = _start(c, dataset_id)
    sh.wait(c, first["id"], until=("RUNNING",))
    assert c.get(f"{API}/runs/{second['id']}").json()["status"] == "QUEUED"
    for run in (first, second):
        url = f"{API}/runs/{run['id']}"
        for path in ("/verdicts", "/tables", "/tables/verdicts", "/tables/verdicts.tsv",
                     "/record"):
            problem(c.get(url + path), 409, "RUN_NOT_FINISHED")
    problem(c.post(f"{API}/runs/{first['id']}/cancel"), 409, "CONFLICT")   # inline: no cancel
    gate.set()
    assert sh.wait(c, second["id"])["status"] == "SUCCEEDED"
    assert c.get(f"{API}/runs/{second['id']}/verdicts").status_code == 200


def test_rn10_runs_never_overlap(tmp_path):
    with sh.client(str(tmp_path / "data_root"), max_concurrent_runs=1) as c:
        dataset_id = _dataset(c, str(tmp_path / "data"))
        first, second = _start(c, dataset_id), _start(c, dataset_id, seed=1)
        first, second = sh.wait(c, first["id"]), sh.wait(c, second["id"])
        assert first["status"] == second["status"] == "SUCCEEDED"
        assert second["started_at"] >= first["finished_at"]
        assert [r["id"] for r in c.get(f"{API}/runs").json()] == [first["id"], second["id"]]
        assert c.get(f"{API}/runs", params={"dataset": "ds_000000000000"}).json() == []


def test_rn11_delete_dataset_with_runs(gated):
    c, dataset_id, gate = gated
    running = _start(c, dataset_id)
    queued = _start(c, dataset_id)
    sh.wait(c, running["id"], until=("RUNNING",))
    problem(c.delete(f"{API}/datasets/{dataset_id}"), 409, "CONFLICT")
    cancelled = c.post(f"{API}/runs/{queued['id']}/cancel")
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "CANCELLED"
    problem(c.delete(f"{API}/datasets/{dataset_id}"), 409, "CONFLICT")
    gate.set()
    sh.wait(c, running["id"])
    assert c.delete(f"{API}/datasets/{dataset_id}").status_code == 204
    for run in (running, queued):
        problem(c.get(f"{API}/runs/{run['id']}"), 404, "NOT_FOUND")
    assert c.get(f"{API}/runs").json() == []


def test_dataset_counts_its_runs(gated):
    c, dataset_id, gate = gated
    url = f"{API}/datasets/{dataset_id}"
    assert (c.get(url).json()["n_runs"], c.get(url).json()["latest_run"]) == (0, None)
    first = _start(c, dataset_id)
    sh.wait(c, first["id"], until=("RUNNING",))
    assert c.get(url).json()["latest_run"] == {"id": first["id"], "status": "RUNNING"}
    second = _start(c, dataset_id)
    for d in (c.get(url).json(), *c.get(f"{API}/datasets").json()):
        assert (d["n_runs"], d["latest_run"]) == (2, {"id": second["id"], "status": "QUEUED"})
    gate.set()
    sh.wait(c, second["id"])
    assert c.get(url).json()["latest_run"] == {"id": second["id"], "status": "SUCCEEDED"}


def test_create_run_errors(tmp_path):
    with sh.client(str(tmp_path / "data_root")) as c:
        problem(c.post(f"{API}/runs", json={"dataset": "ds_000000000000"}), 404, "NOT_FOUND")
        dataset_id = _dataset(c, str(tmp_path / "data"))
        r = c.post(f"{API}/runs", json={"dataset": dataset_id,
                                        "settings": {"hypotheses": ["XYZ"]}})
        problem(r, 422, "INVALID_SPEC")
        problem(c.post(f"{API}/runs", json={}), 422, "REQUEST_INVALID")
        assert c.get(f"{API}/runs").json() == []


# --- Process executor --------------------------------------------------------------------------

def test_rn09_process_executor_gives_identical_tables(tiny_run, tmp_path):
    _, _, _, expected, _ = tiny_run
    with sh.client(str(tmp_path / "data_root"), executor="process") as c:
        run = sh.wait(c, _start(c, _dataset(c, str(tmp_path / "data")))["id"])
        assert run["status"] == "SUCCEEDED", run["error"]
        assert run["progress"]["tasks_done"] == 18
        for name in TABLES:
            page = c.get(f"{API}/runs/{run['id']}/tables/{name}", params={"limit": 5000})
            assert [tuple(r) for r in page.json()["rows"]] == expected[name][1], name


@pytest.mark.slow
def test_rn08_cancel_with_the_process_executor(tmp_path):
    with sh.client(str(tmp_path / "data_root"), executor="process",
                   job_target=sh.sleeping) as c:
        registry = c.app.state.registry
        dataset_id = _dataset(c, str(tmp_path / "data"))
        running, queued = _start(c, dataset_id), _start(c, dataset_id)
        sh.wait(c, running["id"], until=("RUNNING",))
        for _ in range(500):
            handle = registry.get_run(running["id"]).handle
            if handle is not None:
                break
            threading.Event().wait(0.02)
        assert handle is not None and handle.process.is_alive()

        r = c.post(f"{API}/runs/{queued['id']}/cancel")
        assert r.status_code == 200 and r.json()["status"] == "CANCELLED"
        r = c.post(f"{API}/runs/{running['id']}/cancel")
        assert r.status_code == 200 and r.json()["status"] == "CANCELLED"
        assert not handle.process.is_alive() and handle.process.exitcode is not None
        problem(c.get(f"{API}/runs/{running['id']}/verdicts"), 409, "RUN_NOT_FINISHED")
        problem(c.post(f"{API}/runs/{running['id']}/cancel"), 409, "CONFLICT")

        never = c.get(f"{API}/runs/{queued['id']}").json()
        assert never["started_at"] is None
        statuses = [json.loads(d)["status"] for _, n, d in
                    sh.parse_sse(c.get(f"{API}/runs/{queued['id']}/events").text)
                    if n == "run.status"]
        assert statuses == ["QUEUED", "CANCELLED"]


def test_a_job_that_cannot_start_fails_its_run(tmp_path, monkeypatch):
    def refuse(*args, **kwargs):
        raise OSError("cannot spawn")

    with sh.client(str(tmp_path / "data_root")) as c:
        monkeypatch.setattr(c.app.state.jobs.executor, "start", refuse)
        r = c.post(f"{API}/runs", json={"dataset": _dataset(c, str(tmp_path / "data"))})
        assert r.status_code == 202 and r.json()["status"] == "QUEUED"
        run = sh.wait(c, r.json()["id"])
        assert (run["status"], run["error"]["detail"]) == ("FAILED", "OSError: cannot spawn")
