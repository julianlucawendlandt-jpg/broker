"""Feature discovery through the API (discovery spec section 9): API-01 .. API-12, with DS-08
(auto apply) in API-12. Deviations in docs/DISCOVERY_SPEC_CHANGES.md."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from data.adapters import base
from data.adapters.utils.discovery import BudgetExceeded, DiscoveryError
from data.discovery import registry as discovery_modules
from data.discovery.kmer_assoc import KmerAssocModule
from discovery_draft import NAME, SPEC, dataset, make_draft
from service import convert
from service import models as m
from service.app import sse
from service.errors import LimitExceeded
from service.jobs import BuilderJobs, WorkerLimits
from service.registry import Registry
from service_helpers import API, client, parse_sse, problem, snapshot

# The last step's strength subsamples must hold MIN_SUBSAMPLE_UNITS (1000) units: 0.8 x 0.8 of
# 1700 units do.
N_DATA = 1700
SCHEME = {"type": "adaptive", "seed": 7, "cap": 0.8, "schedule": [0.8],
          "strength": {"b": 5, "subsample": 0.8}}
REQUEST = {"module": "test_fixed", "scheme": SCHEME}
KEYS = ["kmer:ATGAT", "kmer:CTGAC", "kmer:GCGCG"]      # FIXED_SET in final order (ties by key)
TEXT = SPEC.format(name=NAME)


def parts(files: list[tuple[str, bytes]]) -> list[tuple[str, tuple[str, bytes]]]:
    return [("files", (rel, data)) for rel, data in files]


def new_draft(c, name: str = NAME) -> str:
    """A draft of the demo adapter with its fixture; no discovery data."""
    r = c.post(f"{API}/adapter-drafts", json={"name": name, "version": "1.0.0"})
    assert r.status_code == 201, r.text
    draft_id = r.json()["id"]
    put_spec(c, draft_id, SPEC.format(name=name))
    r = c.post(f"{API}/adapter-drafts/{draft_id}/fixture", files=parts(dataset(40, 1001,
                                                                               name=name)))
    assert r.status_code == 200 and r.json()["problems"] == [], r.text
    return draft_id


def put_spec(c, draft_id: str, text: str) -> dict:
    r = c.put(f"{API}/adapter-drafts/{draft_id}/files/adapter.yaml", json={"text": text})
    assert r.status_code == 200, r.text
    return r.json()


def spec_text(c, draft_id: str) -> str:
    return c.get(f"{API}/adapter-drafts/{draft_id}/files/adapter.yaml").json()["text"]


def events(c, job_id: str) -> list[tuple[str, dict]]:
    """(event, data) of the job, once it ended."""
    return [(e, json.loads(d)) for _, e, d in parse_sse(c.get(f"{API}/jobs/{job_id}/events").text)]


def discover(c, draft_id: str, body: dict) -> list[tuple[str, dict]]:
    r = c.post(f"{API}/adapter-drafts/{draft_id}/discover", json=body)
    assert r.status_code == 202, r.text
    return events(c, r.json()["job_id"])


def apply(c, draft_id: str, run_id: str, selection: dict, **extra):
    return c.post(f"{API}/adapter-drafts/{draft_id}/discovery/runs/{run_id}/apply",
                  json={"selection": selection, **extra})


@pytest.fixture(scope="module")
def svc(tmp_path_factory):
    work = tmp_path_factory.mktemp("discovery_api")
    with client(str(work / "root"), adapter_home=str(work / "home"), discovery_test_modules=True,
                discovery_max_mb=1) as c:
        yield c
    base.use_store(None)


@pytest.fixture(scope="module")
def session(svc):
    """A draft with discovery data and the events of a review run of test_fixed."""
    draft_id = new_draft(svc)
    r = svc.put(f"{API}/adapter-drafts/{draft_id}/discovery-data", files=parts(dataset(N_DATA, 1)))
    assert r.status_code == 200, r.text
    found = discover(svc, draft_id, REQUEST)
    run_id = next(d["run_id"] for e, d in found if d.get("stage") == "run_id")
    return SimpleNamespace(c=svc, id=draft_id, events=found, run_id=run_id)


def test_api01_modules(svc):
    found = {x["name"]: x for x in svc.get(f"{API}/discovery/modules").json()}
    assert set(found) == {"test_fixed", "test_random_kmer", "test_planted_oracle", "kmer_assoc",
                          "gapped_pair"}
    assert found["test_fixed"]["allowed_schemes"] == ["adaptive"]
    assert found["kmer_assoc"]["score_description"] == KmerAssocModule().info.score_description
    assert found["test_random_kmer"]["allowed_schemes"] == ["adaptive", "blind"]
    assert found["test_planted_oracle"]["params_schema"]["properties"]["k"]["maximum"] == 8
    assert discovery_modules.modules() == {}         # the doubles need the flag; none in production


def test_api02_discovery_data(svc):
    c = svc
    draft_id = new_draft(c, "disc_data")
    url = f"{API}/adapter-drafts/{draft_id}/discovery-data"
    info = c.put(url, files=parts(dataset(30, 2, name="disc_data"))).json()
    assert info["discovery_data"]["n_files"] == 3 and info["discovery"] is None
    assert len(info["discovery_data"]["sha256"]) == 64
    assert c.delete(url).json()["discovery_data"] is None
    problem(c.put(url, files=[("files", ("r1.csv", b"x"))]), 422, "UPLOAD_INVALID")
    big = parts(dataset(30, 2)) + [("files", ("big.bin", b"\0" * (2 << 20)))]
    problem(c.put(url, files=big), 413, "PAYLOAD_TOO_LARGE")
    assert c.get(f"{API}/adapter-drafts/{draft_id}").json()["discovery_data"] is None
    # API-03, no data
    problem(c.post(f"{API}/adapter-drafts/{draft_id}/discover", json=REQUEST), 409,
            "DISCOVERY_DATA_MISSING")


def test_discovery_data_from_a_snapshot(svc, tmp_path):
    """PUT .../discovery-data/from-snapshot takes every file of a committed snapshot, as an
    upload of the same files would."""
    c = svc
    draft_id = new_draft(c, "disc_snap")
    url = f"{API}/adapter-drafts/{draft_id}/discovery-data"
    files = dataset(30, 2, name="mpra_polysome")      # a known adapter, so the snapshot commits
    for rel, content in files:
        (tmp_path / rel).write_bytes(content)
    snap = snapshot(c, str(tmp_path))
    problem(c.put(f"{url}/from-snapshot", json={"snapshot_id": "snap_0000000000000000"}), 404,
            "NOT_FOUND")
    from_snapshot = c.put(f"{url}/from-snapshot", json={"snapshot_id": snap["id"]})
    assert from_snapshot.status_code == 200, from_snapshot.text
    uploaded = c.put(url, files=parts(files)).json()
    assert from_snapshot.json()["discovery_data"] == uploaded["discovery_data"]
    assert uploaded["discovery_data"]["n_files"] == len(files)
    pending = c.post(f"{API}/snapshots").json()
    problem(c.put(f"{url}/from-snapshot", json={"snapshot_id": pending["id"]}), 409,
            "SNAPSHOT_NOT_COMMITTED")


def test_api03_request_errors(session):
    c, url = session.c, f"{API}/adapter-drafts/{session.id}/discover"
    problem(c.post(url, json={**REQUEST, "module": "nope"}), 404, "DISCOVERY_MODULE_UNKNOWN")
    for scheme, module in (("insample", "test_planted_oracle"), ("blind", "test_fixed")):
        problem(c.post(url, json={"module": module, "scheme": {**SCHEME, "type": scheme}}), 422,
                "SCHEME_NOT_ALLOWED")
    body = problem(c.post(url, json={"module": "test_random_kmer", "params": {"k": 99},
                                     "scheme": {**SCHEME, "cap": 0.9}}), 422, "PARAMS_INVALID")
    assert len(body["problems"]) == 2 and any("k" in p for p in body["problems"])
    problem(c.post(url, json={"module": "test_fixed"}), 422, "REQUEST_INVALID")
    problem(c.post(url, json={**REQUEST, "apply": "auto"}), 422, "PARAMS_INVALID")
    put_spec(c, session.id, "spec_version: 1\n")
    problem(c.post(url, json=REQUEST), 409, "DATA_STAGES_INVALID")
    put_spec(c, session.id, TEXT)


def test_api04_discover_job(session):
    names = [(e, d.get("stage")) for e, d in session.events]
    assert names == [("job.status", None), ("stage.finished", "check"),
                     ("stage.finished", "build_data"), ("stage.finished", "run_id"),
                     ("stage.finished", "step_0"), ("stage.finished", "write"),
                     ("job.status", None)]
    assert [d["status"] for e, d in session.events if e == "job.status"] == [
        "RUNNING", "SUCCEEDED"]
    step = next(d for _, d in session.events if d.get("stage") == "step_0")
    assert (step["fraction"], step["n_candidates"], step["n_strong"]) == (0.8, 3, 3)
    for e, d in session.events:                      # every event is a declared schema
        m.JOB_EVENTS[e].model_validate(d)


def test_api05_one_job_per_draft(session):
    c, draft = session.c, f"{API}/adapter-drafts/{session.id}"
    job = c.post(f"{draft}/discover", json=REQUEST).json()["job_id"]
    assert c.get(draft).json()["active_job"] == {"job_id": job, "kind": "discover"}
    problem(c.post(f"{draft}/discover", json=REQUEST), 409, "JOB_ACTIVE")
    problem(c.put(f"{draft}/discovery-data", files=parts(dataset(30, 2))), 409, "JOB_ACTIVE")
    problem(c.delete(f"{draft}/discovery-data"), 409, "JOB_ACTIVE")
    problem(apply(c, session.id, session.run_id, {"kind": "all_strong"}), 409, "JOB_ACTIVE")
    problem(c.delete(f"{draft}/discovery"), 409, "JOB_ACTIVE")
    problem(c.post(f"{draft}/validate"), 409, "CONFLICT")
    found = events(c, job)                           # the same request: the run is reused
    assert next(d["run_id"] for _, d in found if d.get("stage") == "run_id") == session.run_id
    assert "write" not in [d.get("stage") for _, d in found]
    assert c.get(draft).json()["active_job"] is None


def test_api06_state(session):
    state = session.c.get(f"{API}/adapter-drafts/{session.id}/discovery").json()
    assert state["data"]["n_files"] == 3 and state["applied"] is None
    (run,) = state["runs"]
    assert (run["run_id"], run["module"], run["stop"]) == (
        session.run_id, {"name": "test_fixed", "version": "0.1.0"}, "CAP")
    assert (run["n_candidates"], run["n_strong"], run["applied"], run["stale"]) == (
        3, 3, False, False)
    assert run["consumption"]["fraction"] == 0.8 and run["consumption"]["steps"] == 1


RUN_DETAIL = {"run_id", "module", "params", "scheme", "sequence_field", "data", "consumption",
              "steps", "candidates", "diagnostics", "outcome_blind", "applied", "stale"}
CANDIDATE_ROW = {"key", "label", "status", "drop_reason", "strength", "strength_by_step",
                 "first_step", "score", "support", "feature_name_preview"}


def test_api07_run_detail_fields(session):
    """RunDetail and CandidateRow hold the whitelisted fields only: nothing from unconsumed
    units (I-7)."""
    c = session.c
    problem(c.get(f"{API}/adapter-drafts/{session.id}/discovery/runs/r_000000000000"), 404,
            "RUN_NOT_FOUND")
    detail = c.get(f"{API}/adapter-drafts/{session.id}/discovery/runs/{session.run_id}").json()
    assert set(m.RunDetail.model_fields) == set(detail) == RUN_DETAIL
    assert set(m.CandidateRow.model_fields) == CANDIDATE_ROW
    assert all(set(row) == CANDIDATE_ROW for row in detail["candidates"])
    assert [r["key"] for r in detail["candidates"]] == KEYS
    assert [r["feature_name_preview"] for r in detail["candidates"]] == [
        "disc_kmer_atgat", "disc_kmer_ctgac", "disc_kmer_gcgcg"]
    assert {r["status"] for r in detail["candidates"]} == {"STRONG"}
    assert detail["consumption"]["n_units"] == detail["steps"][0]["n_units"]
    assert detail["sequence_field"] == "seq" and detail["outcome_blind"] is False


def test_api08_apply(session):
    c, draft = session.c, f"{API}/adapter-drafts/{session.id}"
    problem(apply(c, session.id, "r_000000000000", {"kind": "all_strong"}), 404, "RUN_NOT_FOUND")
    problem(apply(c, session.id, session.run_id, {"kind": "keys", "keys": ["kmer:AAAAA"]}), 422,
            "CANDIDATE_UNKNOWN")
    problem(apply(c, session.id, session.run_id, {"kind": "top_n", "n": 1},
                  name_prefix="Bad"), 422, "PARAMS_INVALID")
    r = apply(c, session.id, session.run_id, {"kind": "keys", "keys": ["kmer:CTGAC"]})
    assert r.status_code == 200, r.text
    info = r.json()
    assert info["discovery"] == {"run": session.run_id, "applied_keys": ["kmer:CTGAC"],
                                 "stale": False}
    assert info["problems"] == []
    assert "learned/disc_kmer_ctgac.json" in {f["path"] for f in info["files"]}
    state = c.get(f"{draft}/discovery").json()
    assert state["applied"] == info["discovery"] and state["runs"][0]["applied"] is True
    # the file API never changes what discovery owns
    problem(c.put(f"{draft}/files/learned/disc_kmer_ctgac.json", json={"text": "{}"}), 409,
            "FILE_OWNED_BY_DISCOVERY")
    problem(c.delete(f"{draft}/files/learned/disc_kmer_ctgac.json"), 409,
            "FILE_OWNED_BY_DISCOVERY")
    # BA-4: the validation report of the applied draft
    job = c.post(f"{draft}/validate").json()["job_id"]
    assert events(c, job)[-1] == ("job.status", {"status": "SUCCEEDED"})
    report = c.get(f"{draft}/validation").json()
    assert report["ok"] is True, report["problems"]
    learned = next(f for f in report["dataset"]["features"] if f["name"] == "disc_kmer_ctgac")
    assert set(learned["dropped"]) <= {"USED_FOR_DISCOVERY", "SEQ_TOO_SHORT"}
    assert report["dataset"]["discovery_overlap"] == {
        "run": session.run_id, "n_overlap": 0, "fraction": 0.0, "independent": True}


def test_api09_stale(session):
    c, draft = session.c, f"{API}/adapter-drafts/{session.id}"
    text = spec_text(c, session.id)
    assert text.count("    default: 1\n") == 1
    info = put_spec(c, session.id, text.replace("    default: 1\n", "    default: 2\n"))
    assert info["discovery"]["stale"] is True
    assert c.get(f"{draft}/discovery").json()["runs"][0]["stale"] is True
    problem(apply(c, session.id, session.run_id, {"kind": "all_strong"}), 409, "RUN_STALE")
    assert put_spec(c, session.id, text)["discovery"]["stale"] is False


def test_api10_name_clash(session):
    c = session.c
    text = spec_text(c, session.id)
    entry = ("  - name: DISC_KMER_GCGCG\n    components: [last3]\n    plant: {trend: {}}\n"
             "    description: hand-written\n")
    put_spec(c, session.id, text.replace("catalog:\n", "catalog:\n" + entry, 1))
    body = problem(apply(c, session.id, session.run_id, {"kind": "all_strong"}), 422,
                   "FEATURE_NAME_CLASH")
    assert body["problems"][0].startswith("disc_kmer_gcgcg:")
    put_spec(c, session.id, text)


def test_api11_clear(session):
    c, draft = session.c, f"{API}/adapter-drafts/{session.id}"
    info = c.delete(f"{draft}/discovery").json()
    assert info["discovery"] is None and info["problems"] == []
    assert not any(f["path"].startswith("learned/") for f in info["files"])
    assert spec_text(c, session.id) == TEXT
    state = c.get(f"{draft}/discovery").json()       # the data and the runs stay
    assert state["data"] is not None and len(state["runs"]) == 1


def test_api12_auto_apply(session):
    """DS-08: apply auto writes the run's auto_selection when the run ends (stage apply); a
    selection that fails fails the job, and the run stays for review."""
    c, draft = session.c, f"{API}/adapter-drafts/{session.id}"
    body = {**REQUEST, "scheme": {**SCHEME, "seed": 8}, "apply": "auto",
            "auto_selection": {"kind": "all_strong"}}
    found = discover(c, session.id, body)
    run_id = next(d["run_id"] for _, d in found if d.get("stage") == "run_id")
    assert run_id != session.run_id
    applied = [d for _, d in found if d.get("stage") == "apply"]
    assert [(d["status"], d["run_id"]) for d in applied] == [("OK", run_id)]
    assert found[-1] == ("job.status", {"status": "SUCCEEDED"})
    assert c.get(draft).json()["discovery"] == {"run": run_id, "applied_keys": KEYS,
                                                "stale": False}
    assert [r["run_id"] for r in c.get(f"{draft}/discovery").json()["runs"]] == [run_id]
    found = discover(c, session.id, {**body, "auto_selection": {"kind": "keys",
                                                                "keys": ["kmer:AAAAA"]}})
    assert [d["status"] for _, d in found if d.get("stage") == "apply"] == ["FAILED"]
    error = next(d for e, d in found if e == "job.error")
    assert (error["status"], error["code"]) == (422, "CANDIDATE_UNKNOWN")
    assert found[-1] == ("job.status", {"status": "FAILED"})
    assert c.get(draft).json()["discovery"]["applied_keys"] == KEYS


@pytest.mark.parametrize("exc, status, code", [
    (LimitExceeded("WALL", 4200.0, 4201.0), 422, "DISCOVERY_BUDGET_EXCEEDED"),
    (BudgetExceeded("the discovery module ran longer than 1 s"), 422,
     "DISCOVERY_BUDGET_EXCEEDED"),
    (DiscoveryError("DISCOVERY_MODULE_FAILED", ["ValueError: boom"]), 500,
     "DISCOVERY_MODULE_FAILED"),
    (DiscoveryError("DISCOVERY_MODULE_CONTRACT_VIOLATION", ["EC-01: not a CandidateSet"]), 422,
     "DISCOVERY_MODULE_CONTRACT_VIOLATION"),
    (LimitExceeded("MEMORY", 4096.0, 5000.0), 422, "LIMIT_EXCEEDED"),
], ids=["wall", "budget", "module_failed", "contract", "memory"])
def test_api12_job_errors(tmp_path, exc, status, code):
    """A discover job's failure is its job.error; the worker's wall limit is steps x (b + 1) x
    max_seconds_per_call + 600 s, its CPU limit at least as much."""
    drafts, draft_id = make_draft(str(tmp_path), n_data=30)
    seen = {}

    def run(task, payload, limits, on_event=None):
        seen.update(task=task, module=payload["module"], limits=limits)
        raise exc

    registry = Registry()
    jobs = BuilderJobs(registry, drafts, drafts.home, WorkerLimits(), run=run)
    request = convert.discovery_request(m.DiscoveryRequest.model_validate(REQUEST))
    job = registry.get_job(jobs.discover(draft_id, "test_fixed", request, True))
    found = [(e, json.loads(d)) for _, e, d in parse_sse("".join(sse(job.events, 0)))]
    assert (seen["task"], seen["module"]) == ("discover", "test_fixed")
    assert (seen["limits"].wall_seconds, seen["limits"].cpu_seconds) == (4200.0, 4200.0)
    error = next(d for e, d in found if e == "job.error")
    assert (error["status"], error["code"]) == (status, code)
    assert found[-1] == ("job.status", {"status": "FAILED"})
