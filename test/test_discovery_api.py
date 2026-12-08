"""Feature discovery through the API on registered datasets (discovery spec section 9, moved to
datasets by separation spec 6.4 and 9.1): API-01 .. API-12. Deviations in
docs/DISCOVERY_SPEC_CHANGES.md and docs/DATA_SPEC_CHANGES.md (DS-24)."""
from __future__ import annotations

import contextlib
import json
import os
from types import SimpleNamespace

import pytest
from discovery_draft import NAME, VERSION, dataset, write_adapter

from data import discovery_runs
from data.adapters import base
from data.adapters.build import publish
from data.adapters.utils.discovery import BudgetExceeded, DiscoveryError
from data.discovery import registry as discovery_modules
from data.discovery.kmer_assoc import KmerAssocModule
from data.features import load as feature_load
from service import convert
from service import models as m
from service.app import sse
from service.errors import LimitExceeded
from service.jobs import DatasetJobs, WorkerLimits
from service.registry import Registry
from service_helpers import API, client, parse_sse, problem

# The last step's strength subsamples must hold MIN_SUBSAMPLE_UNITS (1000) units: 0.8 x 0.8 of
# 1700 units do.
N_DATA = 1700
SCHEME = {"type": "adaptive", "seed": 7, "cap": 0.8, "schedule": [0.8],
          "strength": {"b": 5, "subsample": 0.8}}
REQUEST = {"module": "test_fixed", "scheme": SCHEME}
KEYS = ["kmer:ATGAT", "kmer:CTGAC", "kmer:GCGCG"]      # FIXED_SET in final order (ties by key)


def parts(files: list[tuple[str, bytes]]) -> list[tuple[str, tuple[str, bytes]]]:
    return [("files", (rel, data)) for rel, data in files]


def events(c, job_id: str) -> list[tuple[str, dict]]:
    """(event, data) of the job, once it ended."""
    return [(e, json.loads(d)) for _, e, d in parse_sse(c.get(f"{API}/jobs/{job_id}/events").text)]


def discover(c, dataset_id: str, body: dict) -> tuple[str, list[tuple[str, dict]]]:
    """(job id, its events) of a discovery run."""
    r = c.post(f"{API}/discovery/runs", json={"dataset": dataset_id, **body})
    assert r.status_code == 202, r.text
    assert r.json()["kind"] == "discover"
    return r.json()["job_id"], events(c, r.json()["job_id"])


def upload(c, files) -> str:
    r = c.post(f"{API}/datasets/upload", files=parts(files))
    assert r.status_code == 201, r.text
    return r.json()["id"]


@pytest.fixture(scope="module")
def svc(tmp_path_factory):
    """A service whose adapter store holds the demo adapter (spec_version 1)."""
    work = tmp_path_factory.mktemp("discovery_api")
    home = str(work / "home")
    publish.publish(write_adapter(str(work / "adapter")), home, NAME, VERSION)
    with client(str(work / "root"), adapter_home=home, discovery_test_modules=True) as c:
        yield c
    base.use_store(None)
    feature_load.use_store(None)
    discovery_runs.use_home(None)


@pytest.fixture(scope="module")
def session(svc):
    """A registered dataset of the demo adapter and a review run of test_fixed on it."""
    dataset_id = upload(svc, dataset(N_DATA, 1))
    job, found = discover(svc, dataset_id, REQUEST)
    run_id = next(d["run_id"] for e, d in found if d.get("stage") == "run_id")
    return SimpleNamespace(c=svc, dataset=dataset_id, job=job, events=found, run_id=run_id)


def test_api01_modules(svc):
    found = {x["name"]: x for x in svc.get(f"{API}/discovery/modules").json()}
    assert set(found) == {"test_fixed", "test_random_kmer", "test_planted_oracle", "kmer_assoc",
                          "gapped_pair"}
    assert found["test_fixed"]["allowed_schemes"] == ["adaptive"]
    assert found["kmer_assoc"]["score_description"] == KmerAssocModule().info.score_description
    assert found["test_random_kmer"]["allowed_schemes"] == ["adaptive", "blind"]
    assert found["test_planted_oracle"]["params_schema"]["properties"]["k"]["maximum"] == 8
    assert discovery_modules.modules() == {}         # the doubles need the flag; none in production


def test_api02_the_old_draft_endpoints_are_gone(session):
    c = session.c
    paths = c.get("/openapi.json").json()["paths"]
    assert not [p for p in paths if "discover" in p and "adapter-drafts" in p]
    assert f"{API}/discovery/runs" in paths


def test_api03_request_errors(session):
    c, url = session.c, f"{API}/discovery/runs"
    body = {"dataset": session.dataset, **REQUEST}
    problem(c.post(url, json={**body, "dataset": "ds_nope"}), 404, "NOT_FOUND")
    problem(c.post(url, json={**body, "module": "nope"}), 404, "DISCOVERY_MODULE_UNKNOWN")
    for scheme, module in (("insample", "test_planted_oracle"), ("blind", "test_fixed")):
        problem(c.post(url, json={**body, "module": module,
                                  "scheme": {**SCHEME, "type": scheme}}), 422,
                "SCHEME_NOT_ALLOWED")
    found = problem(c.post(url, json={**body, "module": "test_random_kmer", "params": {"k": 99},
                                      "scheme": {**SCHEME, "cap": 0.9}}), 422, "PARAMS_INVALID")
    assert len(found["problems"]) == 2 and any("k" in p for p in found["problems"])
    problem(c.post(url, json={"dataset": session.dataset, "module": "test_fixed"}), 422,
            "REQUEST_INVALID")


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
    job = session.c.get(f"{API}/jobs/{session.job}").json()
    assert job == {"id": session.job, "kind": "discover", "subject": session.dataset,
                   "status": "SUCCEEDED", "result": {"run_id": session.run_id, "reused": False},
                   "problem": None}
    problem(session.c.get(f"{API}/jobs/job_nope"), 404, "NOT_FOUND")


def test_api05_one_job_per_dataset(session):
    """One job per dataset; a dataset with a running job cannot be deleted. (The storage tables
    are emptied before each test, so the dataset is uploaded again: the same manifest, so the
    run is reused.)"""
    c = session.c
    dataset_id = upload(c, dataset(N_DATA, 1))
    r = c.post(f"{API}/discovery/runs", json={"dataset": dataset_id, **REQUEST})
    job = r.json()["job_id"]
    problem(c.post(f"{API}/discovery/runs", json={"dataset": dataset_id, **REQUEST}), 409,
            "JOB_ACTIVE")
    problem(c.delete(f"{API}/datasets/{dataset_id}"), 409, "JOB_ACTIVE")
    found = events(c, job)
    assert next(d["run_id"] for _, d in found if d.get("stage") == "run_id") == session.run_id
    assert "write" not in [d.get("stage") for _, d in found]
    assert c.get(f"{API}/jobs/{job}").json()["result"] == {"run_id": session.run_id,
                                                           "reused": True}
    assert c.delete(f"{API}/datasets/{dataset_id}").status_code == 204


def test_api06_list_runs(session):
    c = session.c
    (run,) = c.get(f"{API}/discovery/runs", params={"dataset": session.dataset}).json()
    assert (run["run_id"], run["module"], run["stop"], run["adapter"]) == (
        session.run_id, {"name": "test_fixed", "version": "0.1.0"}, "CAP", NAME)
    assert (run["n_candidates"], run["n_strong"], run["dataset_id"]) == (3, 3, "discovery_1")
    assert run["consumption"]["fraction"] == 0.8 and run["consumption"]["steps"] == 1
    assert [r["run_id"] for r in c.get(f"{API}/discovery/runs").json()] == [session.run_id]
    problem(c.get(f"{API}/discovery/runs", params={"dataset": "ds_nope"}), 404, "NOT_FOUND")


RUN_DETAIL = {"run_id", "dataset_id", "adapter", "module", "params", "scheme", "sequence_field",
              "data", "consumption", "steps", "candidates", "diagnostics", "outcome_blind"}
CANDIDATE_ROW = {"key", "label", "status", "drop_reason", "strength", "strength_by_step",
                 "first_step", "score", "support", "feature_name_preview"}


def test_api07_run_detail_fields(session):
    """RunDetail and CandidateRow hold the whitelisted fields only: nothing from unconsumed
    units (I-7)."""
    c = session.c
    problem(c.get(f"{API}/discovery/runs/r_000000000000"), 404, "RUN_NOT_FOUND")
    detail = c.get(f"{API}/discovery/runs/{session.run_id}").json()
    assert set(m.RunDetail.model_fields) == set(detail) == RUN_DETAIL
    assert set(m.CandidateRow.model_fields) == CANDIDATE_ROW
    assert all(set(row) == CANDIDATE_ROW for row in detail["candidates"])
    assert [r["key"] for r in detail["candidates"]] == KEYS
    assert [r["feature_name_preview"] for r in detail["candidates"]] == [
        "disc_kmer_atgat", "disc_kmer_ctgac", "disc_kmer_gcgcg"]
    renamed = c.get(f"{API}/discovery/runs/{session.run_id}", params={"name_prefix": "m_"})
    assert renamed.json()["candidates"][0]["feature_name_preview"] == "m_kmer_atgat"
    assert {r["status"] for r in detail["candidates"]} == {"STRONG"}
    assert detail["consumption"]["n_units"] == detail["steps"][0]["n_units"]
    assert detail["sequence_field"] == "seq" and detail["outcome_blind"] is False
    assert set(detail["data"]) == {"dataset_id", "manifest_fingerprint", "n_units",
                                   "n_replicates"}


def test_api08_learned_sets(session):
    """A selection of a run becomes a learned set; a run with it masks the consumed units."""
    c, url = session.c, f"{API}/discovery/runs/{session.run_id}/learned-sets"
    problem(c.post(f"{API}/discovery/runs/r_000000000000/learned-sets",
                   json={"selection": {"kind": "all_strong"}}), 404, "RUN_NOT_FOUND")
    problem(c.post(url, json={"selection": {"kind": "keys", "keys": ["kmer:AAAAA"]}}), 422,
            "CANDIDATE_UNKNOWN")
    problem(c.post(url, json={"selection": {"kind": "top_n", "n": 1}, "name_prefix": "Bad"}),
            422, "PARAMS_INVALID")
    r = c.post(url, json={"selection": {"kind": "keys", "keys": ["kmer:CTGAC"]}})
    assert r.status_code == 201, r.text
    found = r.json()
    assert (found["adapter"], found["scorer"], found["exclusion"]) == (NAME, "sequence", "MASK")
    assert [f["name"] for f in found["features"]] == ["disc_kmer_ctgac"]
    assert found["discovery"]["run_id"] == session.run_id
    again = c.post(url, json={"selection": {"kind": "keys", "keys": ["kmer:CTGAC"]}}).json()
    assert again["id"] == found["id"]
    assert c.get(f"{API}/learned-sets/{found['id']}").json() == found
    # a build with the learned set (of the same data, uploaded again: see API-05)
    dataset_id = upload(c, dataset(N_DATA, 1))
    r = c.post(f"{API}/datasets/{dataset_id}/features/preview",
               json={"features": {"learned_sets": [found["id"]]}})
    assert r.status_code == 200, r.text
    preview = r.json()
    assert "disc_kmer_ctgac" in {f["name"] for f in preview["features"]}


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
def test_api12_job_errors(exc, status, code):
    """A discover job's failure is its job.error; the worker's wall limit is steps x (b + 1) x
    max_seconds_per_call + 600 s, its CPU limit at least as much."""
    seen = {}

    def run(task, payload, limits, on_event=None):
        seen.update(task=task, module=payload["module"], limits=limits,
                    manifest=payload["manifest"], homes=set(payload) - {"manifest", "module",
                                                                         "testing", "request"})
        raise exc

    @contextlib.contextmanager
    def materialized(entry):
        yield "the manifest"

    registry = Registry()
    entry = SimpleNamespace(dto=SimpleNamespace(id="ds_x"))
    jobs = DatasetJobs(registry, WorkerLimits(), {"home": "h", "learned_home": "l",
                                                  "featurespec_home": "f",
                                                  "discovery_home": "d"}, materialized, run=run)
    request = convert.discovery_request(m.DiscoveryRequest.model_validate(
        {"dataset": "ds_x", **REQUEST}))
    job = registry.get_job(jobs.discover(entry, "test_fixed", request, True))
    found = [(e, json.loads(d)) for _, e, d in parse_sse("".join(sse(job.events, 0)))]
    assert (seen["task"], seen["module"], seen["manifest"]) == ("discover", "test_fixed",
                                                                "the manifest")
    assert seen["homes"] == {"home", "learned_home", "featurespec_home", "discovery_home"}
    assert (seen["limits"].wall_seconds, seen["limits"].cpu_seconds) == (4200.0, 4200.0)
    error = next(d for e, d in found if e == "job.error")
    assert (error["status"], error["code"]) == (status, code)
    assert found[-1] == ("job.status", {"status": "FAILED"})
    assert job.problem.code == code and job.result is None


def test_discovery_and_feature_spec_homes(svc, session, monkeypatch, tmp_path):
    """Runs land in the served discovery home; the homes default to DATA_ROOT/discovery and
    DATA_ROOT/featurespecs unless DISCOVERY_HOME or FEATURESPEC_HOME is set."""
    assert os.path.isdir(os.path.join(discovery_runs.home(), "runs", session.run_id))
    from service.config import ServiceConfig
    monkeypatch.delenv("DISCOVERY_HOME", raising=False)
    monkeypatch.delenv("FEATURESPEC_HOME", raising=False)
    config = ServiceConfig(data_root=str(tmp_path))
    assert config.resolved_discovery_home() == os.path.join(str(tmp_path), "discovery")
    assert config.resolved_featurespec_home() == os.path.join(str(tmp_path), "featurespecs")
    monkeypatch.setenv("DISCOVERY_HOME", "/elsewhere")
    assert config.resolved_discovery_home() == "/elsewhere"
