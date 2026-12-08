"""Stored adapters in the service: isolation (SB-01 .. SB-06), worker determinism (SR-08), the
builder API (AP-01 .. AP-10) and acceptance test AC-02. Adapter builder spec section 10;
deviations in docs/ADAPTER_BUILDER_SPEC_CHANGES.md."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

import storage_helpers
from data import manifest
from data.adapters import base, mpra
from data.adapters.load.adapter import SpecAdapter, local_hooks
from data.adapters.utils.definition import read_definition
from data.adapters.utils.errors import StarlarkError
from data.contracts import ReaderError
from data.features.presets import mpra as mpra_fs
from service import convert
from service.errors import LimitExceeded, WorkerFailed
from service.jobs import WorkerLimits, run_isolated
from service.models import SourceLocation
from service_helpers import API, client, parse_sse, problem, register, upload_files

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = "mpra_polysome_stored"
MPRA_DEF = os.path.join(ROOT, "test", "stored", NAME, "1.0.0")
MCHERRY = os.path.join(ROOT, "tmp", "gse114002_mcherry")
SMALL = WorkerLimits(cpu_seconds=2, memory_mb=256, wall_seconds=60)

HOGS = """
def spin(unit):
    for i in range(2147483647):
        pass
    return True

def hog(unit):
    big = [("x" * 1000) + str(i) for i in range(100000000)]
    return len(big) > 0

def noisy(seq):
    return [hash64("id", seq), rng_normal([seq], 3), orf_classes(seq)]
"""


def read(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


@pytest.fixture(scope="module")
def hooks_def(tmp_path_factory):
    """The stored MPRA definition with the extra hooks of HOGS."""
    root = str(tmp_path_factory.mktemp("hooks") / "def")
    shutil.copytree(MPRA_DEF, root)
    with open(os.path.join(root, "logic", "features.star"), "a", encoding="utf-8") as fh:
        fh.write(HOGS)
    return read_definition(root)


def hook_payload(definition, fn: str, args: list) -> dict:
    """The payload of the "hooks" task: fn of the definition called on args (default params)."""
    params = SpecAdapter.from_definition(definition).param_defaults
    return {"root": definition.root, "definition_hash": definition.definition_hash,
            "params": params, "fn": fn, "args": args, "ids": None, "arity": 1}


# --- Isolation (SB) ----------------------------------------------------------------------------

@pytest.mark.parametrize("fn, kind, limit", [("spin", "CPU", 2), ("hog", "MEMORY", 256)])
def test_sb01_sb02_hook_limits(hooks_def, fn, kind, limit):
    with pytest.raises(LimitExceeded) as err:
        run_isolated("hooks", hook_payload(hooks_def, fn, [{"seq": "ATG"}]), SMALL)
    assert (err.value.kind, err.value.limit) == (kind, limit)
    if kind == "CPU":                                # stopped within cpu_seconds + 2 s
        assert limit < err.value.used < limit + 2


def test_sb03_wall_limit():
    start = time.monotonic()
    with pytest.raises(LimitExceeded) as err:
        run_isolated("service_helpers:sleep_task", {"seconds": 60},
                     WorkerLimits(wall_seconds=1))
    assert (err.value.kind, err.value.limit) == ("WALL", 1)
    assert time.monotonic() - start < 30


def test_sb04_worker_death():
    with pytest.raises(WorkerFailed) as err:
        run_isolated("service_helpers:exit_task", {"code": 3}, SMALL)
    assert err.value.exit_code == 3 and "about to exit" in err.value.stderr_tail


def test_sb05_domain_errors_cross_unchanged():
    events = []
    with pytest.raises(ReaderError) as err:
        run_isolated("service_helpers:reader_error_task",
                     {"path": "r1.csv", "line": 7, "problem": "bad count"}, SMALL,
                     on_event=lambda name, data: events.append((name, data)))
    assert (err.value.path, err.value.line, err.value.problem) == ("r1.csv", 7, "bad count")
    assert str(err.value) == "r1.csv, line 7: bad count"
    assert events == [("note", {"n": 1})]


SB06 = r"""
import os, shutil, sys
from fastapi.testclient import TestClient
from data.adapters import base
from data.adapters.build import publish
from service.app import create_app
from service.config import ServiceConfig
from service_helpers import register

work, definition, database_url = sys.argv[1], sys.argv[2], sys.argv[3]
home = os.path.join(work, "home")
publish.publish(definition, home, "mpra_polysome_stored", "1.0.0", reserved=base.builtins())
shutil.copytree(os.path.join(definition, "fixture"), os.path.join(work, "data"))
config = ServiceConfig(data_root=os.path.join(work, "root"), database_url=database_url,
                       adapter_home=home, executor="inline")
with TestClient(create_app(config)) as c:
    r = register(c, os.path.join(work, "data", "manifest.toml"))
    assert r.status_code == 201, r.text
    assert c.get("/api/v1/adapters/mpra_polysome_stored").status_code == 200
print(sorted(m for m in sys.modules if m.split(".")[0] == "starlark" or "starlark_rt" in m))
"""


def test_sb06_service_never_loads_starlark(tmp_path):
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([os.path.join(ROOT, "src"),
                                                        os.path.join(ROOT, "test")])}
    out = subprocess.run([sys.executable, "-c", SB06, str(tmp_path), MPRA_DEF,
                          storage_helpers.database_url()], env=env,
                         capture_output=True, text=True, timeout=600, cwd=ROOT)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().splitlines()[-1] == "[]"


# --- Determinism across workers (SR-08) --------------------------------------------------------

def test_sr08_same_outputs_in_and_across_workers(hooks_def):
    payload = hook_payload(hooks_def, "noisy", list(mpra.FIXTURE_LEADERS))
    local = [local_hooks(hooks_def, payload["params"], "noisy", payload["args"], None, 1)
             for _ in range(2)]
    workers = [run_isolated("hooks", payload, SMALL) for _ in range(2)]
    assert local[0] == local[1] == workers[0] == workers[1]
    assert [x[2] for x in local[0]] == [mpra_fs.orf_classes(s) for s in mpra.FIXTURE_LEADERS]


# --- Service API (AP) --------------------------------------------------------------------------

@pytest.fixture(scope="module")
def svc(tmp_path_factory):
    work = tmp_path_factory.mktemp("svc")
    with client(str(work / "root"), adapter_home=str(work / "home")) as c:
        yield SimpleNamespace(c=c, work=work)
    base.use_store(None)


def new_draft(c, name: str = NAME, version: str = "1.0.0") -> dict:
    r = c.post(f"{API}/adapter-drafts", json={"name": name, "version": version})
    assert r.status_code == 201, r.text
    return r.json()


def put(c, draft_id: str, path: str, text: str) -> dict:
    r = c.put(f"{API}/adapter-drafts/{draft_id}/files/{path}", json={"text": text})
    assert r.status_code == 200, r.text
    return r.json()


def validate(c, draft_id: str) -> list[tuple[int, str, str]]:
    """The events of a validation job of the draft, once it ended."""
    r = c.post(f"{API}/adapter-drafts/{draft_id}/validate")
    assert r.status_code == 202, r.text
    return parse_sse(c.get(f"{API}/jobs/{r.json()['job_id']}/events").text)


def built_through_the_api(c, fixture: str) -> dict:
    """A draft of the stored MPRA made, filled and validated through the API: its id, the job's
    events and the report."""
    draft = new_draft(c)
    put(c, draft["id"], "adapter.yaml", read(os.path.join(MPRA_DEF, "adapter.yaml")))
    put(c, draft["id"], "logic/features.star", read(os.path.join(MPRA_DEF, "logic",
                                                                 "features.star")))
    r = c.post(f"{API}/adapter-drafts/{draft['id']}/fixture", files=upload_files(fixture))
    assert r.status_code == 200, r.text
    assert r.json()["problems"] == []
    events = validate(c, draft["id"])
    report = c.get(f"{API}/adapter-drafts/{draft['id']}/validation").json()
    return {"id": draft["id"], "events": events, "report": report}


@pytest.fixture(scope="module")
def session(svc):
    """The stored MPRA validated through the API; AP-05's rejected publish of an edited draft;
    then published."""
    c = svc.c
    out = built_through_the_api(c, os.path.join(MPRA_DEF, "fixture"))
    star = read(os.path.join(MPRA_DEF, "logic", "features.star"))
    put(c, out["id"], "logic/features.star", star + "\n# edited after validation\n")
    out["rejected"] = c.post(f"{API}/adapter-drafts/{out['id']}/publish")
    put(c, out["id"], "logic/features.star", star)      # the validated content again
    out["published"] = c.post(f"{API}/adapter-drafts/{out['id']}/publish")
    assert out["published"].status_code == 201, out["published"].text
    return SimpleNamespace(**out)


def test_ap01_draft_lifecycle(svc):
    c = svc.c
    draft = new_draft(c, "tiny_assay", "0.1.0")
    assert draft["last_validation"] is None         # the template is valid but has no fixture
    assert [p["problems"] for p in draft["problems"]] == [["missing fixture/manifest.toml"]]
    assert draft["id"] in [d["id"] for d in c.get(f"{API}/adapter-drafts").json()]
    assert c.get(f"{API}/adapter-drafts/{draft['id']}").json() == draft
    assert c.delete(f"{API}/adapter-drafts/{draft['id']}").status_code == 204
    problem(c.get(f"{API}/adapter-drafts/{draft['id']}"), 404, "NOT_FOUND")
    problem(c.post(f"{API}/adapter-drafts", json={"name": "mpra_polysome",
                                                  "version": "1.0.0"}), 409, "ADAPTER_EXISTS")


def test_ap11_rename(svc, session):
    """A draft takes another name and version: adapter.yaml and its record follow, and a
    published or built-in (name, version) is refused."""
    c = svc.c
    draft = new_draft(c, "old_name", "0.1.0")
    r = c.patch(f"{API}/adapter-drafts/{draft['id']}", json={"name": "new_name",
                                                             "version": "0.2.0"})
    assert r.status_code == 200, r.text
    assert (r.json()["name"], r.json()["version"], r.json()["problems"]) == (
        "new_name", "0.2.0", draft["problems"])
    text = c.get(f"{API}/adapter-drafts/{draft['id']}/files/adapter.yaml").json()["text"]
    assert "\nname: new_name\n" in text and "\nversion: 0.2.0\n" in text
    for name, version in ((NAME, "1.0.0"), ("mpra_polysome", "9.0.0")):   # published, built-in
        problem(c.patch(f"{API}/adapter-drafts/{draft['id']}",
                        json={"name": name, "version": version}), 409, "ADAPTER_EXISTS")
    problem(c.patch(f"{API}/adapter-drafts/{draft['id']}", json={"name": "Bad Name",
                                                                 "version": "0.2.0"}),
            422, "SPEC_INVALID")
    problem(c.patch(f"{API}/adapter-drafts/0123456789abcdef", json={"name": "any_name",
                                                                    "version": "0.1.0"}),
            404, "NOT_FOUND")
    assert c.get(f"{API}/adapter-drafts/{draft['id']}").json()["name"] == "new_name"


def test_ap02_a_bad_file_is_stored_with_its_problems(svc):
    c = svc.c
    draft = new_draft(c, "bad_assay", "0.1.0")
    text = read(os.path.join(MPRA_DEF, "adapter.yaml")).replace(
        "name: mpra_polysome_stored", "name: bad_assay").replace("version: 1.0.0",
                                                                 "version: 0.1.0")
    text = text.replace("    encode: {categorical: {}}", "    encodee: {categorical: {}}")
    info = put(c, draft["id"], "adapter.yaml", text)
    assert [p["code"] for p in info["problems"]] == ["SPEC_INVALID"]
    assert any("features[0].encodee" in line for line in info["problems"][0]["problems"])
    assert c.get(f"{API}/adapter-drafts/{draft['id']}/files/adapter.yaml").json()["text"] == text


def test_ap03_fixture_needs_a_manifest(svc, tmp_path):
    draft = new_draft(svc.c, "no_manifest", "0.1.0")
    (tmp_path / "r1.csv").write_text("utr,00\nACGT,1\n", encoding="utf-8")
    problem(svc.c.post(f"{API}/adapter-drafts/{draft['id']}/fixture",
                       files=upload_files(str(tmp_path))), 422, "UPLOAD_INVALID")


def test_ap04_validation_job(session):
    names = [e for _, e, _ in session.events]
    assert names[0] == "job.status" and names[-1] == "job.status"
    assert json.loads(session.events[-1][2]) == {"status": "SUCCEEDED"}
    assert names.count("stage.finished") == 4 and names.count("check.finished") == 8
    report = session.report
    assert report["ok"] is True and report["problems"] == []
    assert [(s["stage"], s["status"]) for s in report["stages"]] == [
        ("spec", "OK"), ("logic", "OK"), ("build", "OK"), ("conformance", "OK")]
    assert [x["check"] for x in report["conformance"]] == [f"CF-0{k}" for k in range(1, 9)]
    assert all(x["passed"] for x in report["conformance"])
    assert report["dataset"]["n_positions"] == 3 and report["qc"] is not None


def test_ap05_edited_after_validation(session):
    body = problem(session.rejected, 409, "DRAFT_NOT_VALIDATED")
    assert "changed after its last validation" in body["detail"]


def test_ap06_preview(svc, session):
    r = svc.c.post(f"{API}/adapter-drafts/{session.id}/preview",
                   json={"feature": "uaug_oof", "n_units": 200})
    assert r.status_code == 200, r.text
    preview = r.json()
    assert (preview["feature"], preview["role"]) == ("uaug_oof", "hypothesis")
    assert len(preview["units"]) == 8                  # the fixture's kept leaders
    for u in preview["units"]:
        assert u["value"] is mpra_fs.orf_classes(u["fields"]["seq"])["uaug_oof"]
    problem(svc.c.post(f"{API}/adapter-drafts/{session.id}/preview",
                       json={"feature": "nope", "n_units": 5}), 422, "SPEC_INVALID")


def test_ap07_adapters_lists_both_kinds(svc, session):
    found = {a["name"]: a for a in svc.c.get(f"{API}/adapters").json()}
    assert {n: found[n]["kind"] for n in ("ribo", "mpra_polysome", NAME)} == {
        "ribo": "builtin", "mpra_polysome": "builtin", NAME: "stored"}
    published = session.published.json()
    assert found[NAME] == published and published["definition_hash"] == read_definition(
        MPRA_DEF).definition_hash


def test_ap08_delete_refuses_used_and_builtin_adapters(svc, session):
    c = svc.c
    data = svc.work / "ap08"
    shutil.copytree(os.path.join(MPRA_DEF, "fixture"), data)
    r = register(c, str(data / "manifest.toml"))
    assert r.status_code == 201, r.text
    assert [w["code"] for w in r.json()["warnings"]] == ["ADAPTER_VERSION_NOT_PINNED"]
    problem(c.delete(f"{API}/adapters/{NAME}/1.0.0"), 409, "CONFLICT")
    problem(c.delete(f"{API}/adapters/mpra_polysome/1.0.0"), 409, "CONFLICT")
    problem(c.delete(f"{API}/adapters/{NAME}/9.9.9"), 404, "NOT_FOUND")


def test_ap09_import_makes_a_draft(svc, session):
    c = svc.c
    exported = c.get(f"{API}/adapters/{NAME}/1.0.0/export")
    assert exported.status_code == 200 and exported.headers["content-type"] == "application/zip"
    r = c.post(f"{API}/adapters/import", files={"file": ("a.zip", exported.content,
                                                         "application/zip")})
    assert r.status_code == 201, r.text
    assert (r.json()["name"], r.json()["version"]) == (NAME, "1.0.0")
    assert r.json()["id"] in [d["id"] for d in c.get(f"{API}/adapter-drafts").json()]
    assert [v["version"] for v in c.get(f"{API}/adapters/{NAME}/versions").json()] == ["1.0.0"]


def test_ap10_active_job_locations_nested_paths(svc):
    """The active job, problem locations and nested file paths (docs/API_SPEC_CHANGES.md AC-46)."""
    c = svc.c
    draft = new_draft(c, "ba_assay", "0.1.0")
    assert draft["active_job"] is None
    # A nested path sent as one percent-encoded segment reaches the file.
    text = "def helper(seq):\n    return 1\n"
    put(c, draft["id"], "logic%2Fhelpers.star", text)
    r = c.get(f"{API}/adapter-drafts/{draft['id']}/files/logic%2Fhelpers.star")
    assert r.json() == {"path": "logic/helpers.star", "text": text}
    # The draft names its running validation job, and no job once it ended.
    job = c.post(f"{API}/adapter-drafts/{draft['id']}/validate").json()["job_id"]
    assert c.get(f"{API}/adapter-drafts/{draft['id']}").json()["active_job"] == {
        "job_id": job, "kind": "validate"}
    parse_sse(c.get(f"{API}/jobs/{job}/events").text)
    after = c.get(f"{API}/adapter-drafts/{draft['id']}").json()
    assert (after["active_job"], after["last_validation"]["job_id"]) == (None, job)
    # A Starlark error locates its file (relative to the draft) and position.
    found = convert.problem(StarlarkError("RUNTIME", "boom", file="features.star", line=3, col=5))
    assert found.location == SourceLocation(path="logic/features.star", line=3, column=5)
    assert convert.problem(StarlarkError("RUNTIME", "boom")).location is None


# --- Acceptance (AC-02, M2) --------------------------------------------------------------------

@pytest.mark.slow
@pytest.mark.skipif(not os.path.isdir(MCHERRY), reason="mCherry data not in tmp/")
def test_ac02_mcherry_through_the_api(tmp_path):
    text = read(os.path.join(MCHERRY, "manifest.toml"))
    settings = {"seed": 11, "hypotheses": ["UAUG", "UORF", "KOZAK", "SHUFFLED"]}
    verdicts = {}
    with client(str(tmp_path / "root"), adapter_home=str(tmp_path / "home"),
                max_snapshot_mb=8192, max_file_mb=8192) as c:
        built = built_through_the_api(c, os.path.join(MPRA_DEF, "fixture"))
        assert built["report"]["ok"], built["report"]
        assert c.post(f"{API}/adapter-drafts/{built['id']}/publish").status_code == 201
        for adapter in ("mpra_polysome", NAME):
            folder = tmp_path / adapter             # the declared files, under this manifest
            for rel in manifest.file_paths(manifest.parse(text)):
                os.makedirs((folder / rel).parent, exist_ok=True)
                shutil.copyfile(os.path.join(MCHERRY, rel), folder / rel)
            (folder / "manifest.toml").write_text(
                text.replace('adapter = "mpra_polysome"', f'adapter = "{adapter}"'),
                encoding="utf-8")
            r = register(c, str(folder / "manifest.toml"))
            assert r.status_code == 201, r.text
            run = c.post(f"{API}/runs", json={"dataset": r.json()["id"], "settings": settings})
            assert run.status_code == 202, run.text
            events = parse_sse(c.get(f"{API}/runs/{run.json()['id']}/events").text)
            assert json.loads(events[-1][2])["status"] == "SUCCEEDED", events[-3:]
            verdicts[adapter] = c.get(f"{API}/runs/{run.json()['id']}/verdicts").json()
    base.use_store(None)
    assert verdicts[NAME] == verdicts["mpra_polysome"]
    assert [v["hypothesis"] for v in verdicts[NAME]] == settings["hypotheses"]
