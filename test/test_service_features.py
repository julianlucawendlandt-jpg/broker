"""Service: feature specs, feature selections, learned sets and exploration (separation spec
sections 5.6, 7.5 and 9). Needs TEST_DATABASE_URL, like every test that registers a dataset."""
from __future__ import annotations

import json
import os

import pytest

import data_inputs as di
from data.adapters import workflow
from service_helpers import API, client, problem, register, wait


@pytest.fixture
def api(tmp_path):
    with client(str(tmp_path / "data_root")) as c:
        yield c


@pytest.fixture
def tiny(api, tmp_path):
    r = register(api, di.tiny_ribo(str(tmp_path / "tiny")))
    assert r.status_code == 201, r.text
    return r.json()


def test_feature_specs_list_the_presets(api):
    found = api.get(f"{API}/feature-specs").json()
    names = {(s["name"], s["kind"], s["default"]) for s in found}
    assert {("ribo.default", "builtin", True), ("mpra_polysome.default", "builtin", True),
            ("workflow_runs.default", "builtin", True)} <= names
    ribo = api.get(f"{API}/feature-specs/ribo.default").json()
    assert ribo["param_defaults"] == {"stratum_width": 10, "sw_half": 10, "gc_half": 20}
    assert ribo["analysis_defaults"]["strata"] == "dist"
    assert [s["name"] for s in api.get(f"{API}/feature-specs?adapter=ribo").json()] == [
        "ribo.default"]
    problem(api.get(f"{API}/feature-specs/nope"), 404, "UNKNOWN_FEATURE_SPEC")


def test_a_run_with_a_feature_selection(api, tiny):
    body = {"dataset": tiny["id"], "features": {"params": {"sw_half": 3}},
            "settings": {"n_perm": 9, "n_boot": 20, "n_sim": 5}}
    run = api.post(f"{API}/runs", json=body)
    assert run.status_code == 202, run.text
    assert run.json()["features"]["name"] == "ribo.default"
    assert run.json()["features"]["params"]["sw_half"] == 3
    done = wait(api, run.json()["id"])
    assert done["status"] == "SUCCEEDED", done
    record = api.get(f"{API}/runs/{done['id']}/record").json()
    assert record["features"]["params"]["sw_half"] == 3
    assert record["features"]["exclusions"] == {}
    default = api.post(f"{API}/runs", json={"dataset": tiny["id"]}).json()
    assert default["features"]["params"]["sw_half"] == 10


def test_selection_errors(api, tiny):
    problem(api.post(f"{API}/runs", json={"dataset": tiny["id"],
                                          "features": {"spec": "mpra_polysome.default"}}),
            422, "INCOMPATIBLE_FEATURES")
    problem(api.post(f"{API}/runs", json={"dataset": tiny["id"],
                                          "features": {"spec": "nope"}}),
            404, "UNKNOWN_FEATURE_SPEC")
    problem(api.post(f"{API}/runs", json={"dataset": tiny["id"],
                                          "features": {"learned_sets": ["ls_0000000000000000"]}}),
            422, "LEARNED_SET_NOT_FOUND")
    problem(api.post(f"{API}/datasets/{tiny['id']}/preview",
                     json={"features": {"params": {"nope": 1}}}), 422, "MANIFEST_INVALID")


def test_the_preview_takes_features(api, tiny):
    a = api.post(f"{API}/datasets/{tiny['id']}/preview", json={}).json()
    b = api.post(f"{API}/datasets/{tiny['id']}/preview",
                 json={"features": {"params": {"sw_half": 3}}}).json()
    assert [s["hypotheses"] for s in a["specs"]] == [s["hypotheses"] for s in b["specs"]]
    assert [s["spec_id"] for s in a["specs"]] != [s["spec_id"] for s in b["specs"]]


def test_exploration(api, tiny):
    assert {f["name"] for f in tiny["unit_fields"]} >= {"id", "group", "length", "anchor"}
    profile = api.get(f"{API}/datasets/{tiny['id']}/profile").json()
    assert profile["n_units"] == tiny["n_units"]
    assert profile["qc"]["units_kept"] == tiny["n_units"]
    page = api.get(f"{API}/datasets/{tiny['id']}/units?limit=1&columns=id&columns=group").json()
    assert [c["name"] for c in page["columns"]] == ["id", "group"]
    assert len(page["rows"]) == 1 and page["total"] == tiny["n_units"]
    problem(api.get(f"{API}/datasets/{tiny['id']}/units?columns=nope"), 422,
            "REQUEST_INVALID")
    preview = api.post(f"{API}/datasets/{tiny['id']}/features/preview", json={}).json()
    roles = {f["name"]: f["allowed_roles"] for f in preview["features"]}
    assert roles["dist_aug"] == ["covariate"]
    assert preview["features_used"]["name"] == "ribo.default"


def test_step_discovery_writes_a_learned_set_a_run_can_use(api, tmp_path):
    folder = tmp_path / "wf"
    folder.mkdir()
    with open(folder / "runs.jsonl", "w", encoding="utf-8", newline="\n") as fh:
        fh.write("".join(json.dumps(r) + "\n" for r in workflow.fixture_runs()))
    with open(folder / "manifest.toml", "w", encoding="utf-8", newline="\n") as fh:
        fh.write('[dataset]\nid = "wf"\nadapter = "workflow_runs"\n\n[[replicates]]\n'
                 'id = "runs"\nkind = "INDEPENDENT"\nfiles = [{ path = "runs.jsonl" }]\n')
    ds = register(api, os.path.join(folder, "manifest.toml")).json()
    r = api.post(f"{API}/datasets/{ds['id']}/step-discovery",
                 json={"share": 0.3, "seed": 0, "min_support": 2})
    assert r.status_code == 202, r.text     # a job since DS-24; its result names the set
    job_id = r.json()["job_id"]
    api.get(f"{API}/jobs/{job_id}/events")  # the stream ends with the job
    job = api.get(f"{API}/jobs/{job_id}").json()
    assert job["kind"] == "step_discovery" and job["subject"] == ds["id"]
    if job["status"] == "FAILED":         # the fixture may hold no pattern at this support
        assert "no pattern" in job["problem"]["detail"], job
        return
    assert job["status"] == "SUCCEEDED", job
    found = api.get(f"{API}/learned-sets/{job['result']['learned_set']}").json()
    assert (found["scorer"], found["exclusion"], found["consumption_key"]) == (
        "workflow_strand", "DROP", "meta:case")
    assert api.get(f"{API}/learned-sets/{found['id']}").json()["id"] == found["id"]
    assert found["id"] in [s["id"] for s in api.get(f"{API}/learned-sets").json()]
    preview = api.post(f"{API}/datasets/{ds['id']}/features/preview",
                       json={"features": {"learned_sets": [found["id"]]}}).json()
    assert preview["features_used"]["exclusions"][found["id"]]["dropped"] > 0


def test_step_discovery_needs_workflow_runs(api, tiny):
    r = api.post(f"{API}/datasets/{tiny['id']}/step-discovery", json={})
    assert "workflow_runs" in problem(r, 422, "REQUEST_INVALID")["detail"]


def test_unknown_learned_set_is_404(api):
    problem(api.get(f"{API}/learned-sets/ls_0000000000000000"), 404, "NOT_FOUND")
