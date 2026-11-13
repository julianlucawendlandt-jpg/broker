"""Service: health, adapters, datasets and spec preview (SV, DS, PV)."""
from __future__ import annotations

import dataclasses
import os

import pytest
from fastapi.testclient import TestClient

import core
import data
import data_inputs as di
import service
from core.types import AnalysisSpec
from data import assemble, manifest, specs
from data.adapters import ribo
from service import app as service_app
from service import models as m
from service.__main__ import parse_args
from service.config import ServiceConfig
from service.errors import UploadInvalid
from service_helpers import API, client, upload_files


@pytest.fixture
def tiny(tmp_path):
    return di.tiny_ribo(str(tmp_path / "tiny"))


@pytest.fixture
def api(tmp_path):
    with client(str(tmp_path / "workspace")) as c:
        yield c


def _register(c, path):
    return c.post(f"{API}/datasets", json={"manifest_path": path})


def _problem(response, status, code):
    assert response.status_code == status, response.text
    body = response.json()
    assert (body["status"], body["code"]) == (status, code)
    assert set(body) == {"type", "title", "status", "code", "detail", "problems"}
    return body


# --- Service and adapters ----------------------------------------------------------------------

def test_sv01_health(api):
    r = api.get(f"{API}/health")
    assert r.status_code == 200
    assert r.json() == {"status": "OK", "api_version": service.__version__,
                        "core_version": core.__version__, "data_version": data.__version__}


def test_sv02_adapters(api):
    r = api.get(f"{API}/adapters")
    assert r.status_code == 200
    (info,) = r.json()
    assert (info["name"], info["version"]) == ("ribo", "1.0.0")
    assert [(p["name"], p["default"]) for p in info["params"][:2]] == [("min_leader", 20),
                                                                       ("pos_max", 300)]
    assert [p["name"] for p in info["params"]] == list(ribo.PARAM_DEFAULTS)
    assert len(info["catalog"]) == 9
    assert [h["name"] for h in info["catalog"]] == [entry[0] for entry in ribo.CATALOG]
    settings = {s["name"]: s for s in info["settings"]}
    assert {k: settings[k]["default"] for k in ("n_folds", "min_total", "prior_sd", "alpha")} == {
        "n_folds": 5, "min_total": 10, "prior_sd": 1.0, "alpha": 0.05}
    assert "bundles" not in settings and "plants" not in settings
    assert {k: settings[k]["type"] for k in ("n_folds", "strata", "hypotheses", "prices")} == {
        "n_folds": "int|null", "strata": "str|null", "hypotheses": "list", "prices": "object"}
    assert api.get(f"{API}/adapters/ribo").json() == info


def test_sv03_unknown_adapter(api):
    _problem(api.get(f"{API}/adapters/rna"), 404, "NOT_FOUND")


def test_analysis_settings_are_the_settable_spec_fields():
    settable = [f.name for f in dataclasses.fields(AnalysisSpec) if f.name not in specs.DERIVED]
    assert list(m.AnalysisSettings.model_fields) == settable


# --- Datasets ----------------------------------------------------------------------------------

def test_ds01_register_tiny_ribo(api, tiny):
    r = _register(api, tiny)
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["id"].startswith("ds_") and len(d["id"]) == 15
    assert (d["dataset_id"], d["source"], d["manifest_path"]) == ("tiny_ribo", "PATH", tiny)
    assert d["adapter"] == {"name": "ribo", "version": "1.0.0"}
    assert (d["n_units"], d["n_groups"], d["channels"]) == (2, 2, ["main"])
    assert d["replicates"] == [{"id": "R1", "kind": "INDEPENDENT", "parent": None},
                               {"id": "R2", "kind": "INDEPENDENT", "parent": None}]
    assert len(d["hypotheses"]) == 9
    assert d["manifest_analysis"]["hypotheses"] == ["AUG", "SW"]
    assert (d["n_runs"], d["latest_run"]) == (0, None)
    qc = d["qc"]
    assert (qc["units_annotated"], qc["units_kept"]) == (6, 2)
    assert [(x["unit_id"], x["reason"]) for x in qc["drops"]] == [
        ("t3", "SHORT_LEADER"), ("t4", "EXCLUDED_GROUP"), ("t5", "BAD_START"),
        ("t6", "NO_READS")]
    assert [(x["replicate"], x["total"], x["assigned"], x["out_of_window"], x["unknown_unit"],
             x["dropped_unit"], x["median_reads"]) for x in qc["reads"]] == [
        ("R1", 22, 10, 5, 0, 7, 5.0), ("R2", 17, 8, 0, 9, 0, 4.0)]
    m_ = manifest.load(tiny)
    b = assemble.build(m_)
    assert (d["fingerprint"], d["dataset_hash"]) == (m_.fingerprint, b.dataset.content_hash)
    assert api.get(f"{API}/datasets/{d['id']}").json() == d
    assert api.get(f"{API}/datasets").json() == [d]


def test_ds02_invalid_manifest_and_unreadable_file(api, tmp_path):
    bad = di.tiny_ribo(str(tmp_path / "rna"), di.TINY_MANIFEST.replace('"ribo"', '"rna"'))
    body = _problem(_register(api, bad), 422, "MANIFEST_INVALID")
    assert any("rna" in p for p in body["problems"])

    repeated = di.tiny_ribo(str(tmp_path / "repeated"))
    with open(os.path.join(os.path.dirname(repeated), "r1.tsv"), "a", encoding="utf-8") as fh:
        fh.write("t1\t3\t2\n")
    body = _problem(_register(api, repeated), 422, "READER_ERROR")
    (line,) = body["problems"]
    assert "r1.tsv" in line and "line 8" in line


def test_ds03_upload_matches_registration(api, tiny):
    by_path = _register(api, tiny).json()
    r = api.post(f"{API}/datasets/upload", files=upload_files(os.path.dirname(tiny)))
    assert r.status_code == 201, r.text
    up = r.json()
    assert up["source"] == "UPLOAD" and up["id"] != by_path["id"]
    assert (up["fingerprint"], up["dataset_hash"]) == (by_path["fingerprint"],
                                                       by_path["dataset_hash"])


def test_ds03_upload_keeps_relative_folders(api, tmp_path):
    text = di.TINY_MANIFEST.replace('path = "r1.tsv"', 'path = "counts/r1.tsv"')
    folder = os.path.dirname(di.tiny_ribo(str(tmp_path / "nested"), text))
    os.makedirs(os.path.join(folder, "counts"))
    os.replace(os.path.join(folder, "r1.tsv"), os.path.join(folder, "counts", "r1.tsv"))
    parts = upload_files(folder)
    assert "counts/r1.tsv" in [name for _, (name, _) in parts]
    r = api.post(f"{API}/datasets/upload", files=parts)
    assert r.status_code == 201, r.text
    assert r.json()["qc"]["reads"][0]["total"] == 22


@pytest.mark.parametrize("bad", ["../escape.tsv", "/abs.tsv", "C:/abs.tsv", "D:rel.tsv",
                                 "a//b.tsv", "./a.tsv", r"a\..\..\b.tsv"])
def test_ds04_upload_rejects_bad_names(api, tiny, tmp_path, bad):
    parts = upload_files(os.path.dirname(tiny)) + [("files", (bad, b"x"))]
    body = _problem(api.post(f"{API}/datasets/upload", files=parts), 422, "UPLOAD_INVALID")
    assert any(repr(bad) in p for p in body["problems"])
    assert not os.path.exists(tmp_path / "workspace" / "uploads")


def test_ds04_upload_needs_a_root_manifest(api, tiny, tmp_path):
    parts = [(f, (("sub/" + n) if n == "manifest.toml" else n, b))
             for f, (n, b) in upload_files(os.path.dirname(tiny))]
    body = _problem(api.post(f"{API}/datasets/upload", files=parts), 422, "UPLOAD_INVALID")
    assert body["problems"] == ["no manifest.toml at the root of the upload"]
    assert not os.path.exists(tmp_path / "workspace" / "uploads")


def test_ds04_upload_paths_reject_windows_absolute_names():
    # Over HTTP, python-multipart reduces such names to their last segment before the service
    # sees them (docs/API_SPEC_CHANGES.md); upload_paths refuses them in any case.
    for bad in (r"C:\abs.tsv", r"\\host\share.tsv"):
        with pytest.raises(UploadInvalid) as err:
            service_app.upload_paths(["manifest.toml", bad])
        assert err.value.problems == (f"{bad!r} is not a relative path",)


def test_ds04_upload_rejects_duplicates():
    with pytest.raises(UploadInvalid) as err:
        service_app.upload_paths(["manifest.toml", "a.tsv", "A.tsv", r"b\c.tsv", "b/c.tsv"])
    assert err.value.problems == ("'a.tsv' is uploaded more than once",
                                  "'b/c.tsv' is uploaded more than once")
    assert service_app.upload_paths(["manifest.toml", r"b\c.tsv"]) == ["manifest.toml", "b/c.tsv"]


def test_ds04_upload_over_the_limit(tiny, tmp_path):
    with client(str(tmp_path / "workspace"), max_upload_mb=0.001) as c:
        r = c.post(f"{API}/datasets/upload", files=upload_files(os.path.dirname(tiny)))
        _problem(r, 413, "UPLOAD_TOO_LARGE")
    assert not os.path.exists(tmp_path / "workspace" / "uploads")


def test_ds04_failed_build_leaves_nothing(api, tmp_path):
    folder = os.path.dirname(di.tiny_ribo(str(tmp_path / "rna"),
                                          di.TINY_MANIFEST.replace('"ribo"', '"rna"')))
    r = api.post(f"{API}/datasets/upload", files=upload_files(folder))
    _problem(r, 422, "MANIFEST_INVALID")
    assert os.listdir(tmp_path / "workspace" / "uploads") == []


def test_ds05_get_and_delete(api, tiny, tmp_path):
    _problem(api.get(f"{API}/datasets/ds_000000000000"), 404, "NOT_FOUND")
    d = api.post(f"{API}/datasets/upload", files=upload_files(os.path.dirname(tiny))).json()
    folder = tmp_path / "workspace" / "uploads" / d["id"]
    assert (folder / "manifest.toml").is_file()
    assert api.delete(f"{API}/datasets/{d['id']}").status_code == 204
    _problem(api.get(f"{API}/datasets/{d['id']}"), 404, "NOT_FOUND")
    _problem(api.delete(f"{API}/datasets/{d['id']}"), 404, "NOT_FOUND")
    assert not folder.exists()


def test_ds06_local_paths_disabled(tiny, tmp_path):
    with client(str(tmp_path / "workspace"), allow_local_paths=False) as c:
        _problem(_register(c, tiny), 403, "LOCAL_PATHS_DISABLED")
        r = c.post(f"{API}/datasets/upload", files=upload_files(os.path.dirname(tiny)))
        assert r.status_code == 201, r.text


def test_register_needs_an_absolute_path(api):
    body = _problem(_register(api, "tiny/manifest.toml"), 422, "REQUEST_INVALID")
    assert body["problems"] == ["manifest_path: Value error, manifest_path must be an absolute "
                                "path"]


# --- Preview -----------------------------------------------------------------------------------

def _preview(c, dataset_id, settings):
    return c.post(f"{API}/datasets/{dataset_id}/preview", json=settings)


def test_pv01_default_preview(api, tiny):
    d = _register(api, tiny).json()
    r = _preview(api, d["id"], {})
    assert r.status_code == 200, r.text
    preview = r.json()
    (s,) = preview["specs"]
    assert s["hypotheses"] == ["AUG", "SW"]
    assert s["bundles"] == {"AUG": ["start", "m3", "p4", "kozak"], "SW": ["sw"]}
    assert (s["strata"], s["n_folds"], s["n_tasks"]) == ("dist", 2, 18)
    assert preview["n_tasks"] == 18
    m_ = manifest.load(tiny)
    b = assemble.build(m_)
    (spec,) = specs.build(b.dataset, b.catalog, ribo.ANALYSIS_DEFAULTS, m_.analysis)
    assert s["spec_id"] == specs.spec_id(spec)
    assert s["spec"]["n_perm"] == 3 and s["spec"]["bundles"] == s["bundles"]


def test_pv02_grouped_preview(api, tiny):
    d = _register(api, tiny).json()
    preview = _preview(api, d["id"], {"hypotheses": ["SW", "ST", "UORF", "AUG"]}).json()
    assert [(s["strata"], s["hypotheses"]) for s in preview["specs"]] == [
        ("dist", ["SW", "AUG"]), ("dist_gc", ["ST"]), ("dist", ["UORF"])]
    assert [s["n_tasks"] for s in preview["specs"]] == [18, 11, 11]
    assert preview["n_tasks"] == 40


def test_pv03_invalid_settings(api, tiny):
    d = _register(api, tiny).json()
    body = _problem(_preview(api, d["id"], {"hypotheses": ["XYZ"]}), 422, "INVALID_SPEC")
    assert "XYZ" in body["detail"]
    body = _problem(_preview(api, d["id"], {"n_permutations": 9}), 422, "REQUEST_INVALID")
    assert body["problems"] == ["n_permutations: Extra inputs are not permitted"]
    _problem(_preview(api, d["id"], {"alpha": 2}), 422, "INVALID_SPEC")
    _problem(_preview(api, d["id"], {"alpha": None}), 422, "REQUEST_INVALID")
    _problem(_preview(api, "ds_000000000000", {}), 404, "NOT_FOUND")


def test_pv_settings_override_the_manifest(api, tiny):
    d = _register(api, tiny).json()
    (s,) = _preview(api, d["id"], {"n_perm": 7, "strata": None}).json()["specs"]
    assert (s["spec"]["n_perm"], s["spec"]["n_boot"]) == (7, 5)
    assert s["strata"] == "dist"                    # the catalog's stratum wins (SP order)


def test_temporary_workspace_is_removed_at_shutdown(tiny):
    app = service_app.create_app(ServiceConfig(executor="inline"))
    with TestClient(app) as c:
        r = c.post(f"{API}/datasets/upload", files=upload_files(os.path.dirname(tiny)))
        assert r.status_code == 201, r.text
        workspace = app.state.workspace.path
        assert os.path.isdir(os.path.join(workspace, "uploads", r.json()["id"]))
    assert not os.path.exists(workspace)


def test_config_is_validated():
    with pytest.raises(ValueError, match="executor"):
        ServiceConfig(executor="thread")
    with pytest.raises(ValueError, match="max_concurrent_runs"):
        ServiceConfig(max_concurrent_runs=0)


def test_cli_options():

    assert parse_args([]) == ServiceConfig()
    config = parse_args(["--port", "9000", "--no-local-paths", "--executor", "inline",
                         "--cors-origin", "http://a", "--cors-origin", "http://b",
                         "--max-upload-mb", "1.5", "--max-concurrent-runs", "2"])
    assert (config.port, config.allow_local_paths, config.executor, config.cors_origins,
            config.max_upload_mb, config.max_concurrent_runs) == (
        9000, False, "inline", ("http://a", "http://b"), 1.5, 2)
