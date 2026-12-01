"""Service: health, adapters, datasets and spec preview (SV, DS, PV)."""
from __future__ import annotations

import dataclasses
import os

import pytest

import core
import data
import data_inputs as di
import service
from core.types import AnalysisSpec
from data import assemble, manifest, specs
from data.adapters import base as adapters
from data.adapters import ribo
from service import app as service_app
from service import models as m
from service.__main__ import parse_args
from service.config import ServiceConfig
from service.errors import UploadInvalid
from service_helpers import API, client, problem, register, snapshot, stage, upload_files


@pytest.fixture
def tiny(tmp_path):
    return di.tiny_ribo(str(tmp_path / "tiny"))


@pytest.fixture
def api(tmp_path):
    with client(str(tmp_path / "data_root")) as c:
        yield c


_register = register


def _left_nothing(c, root) -> None:
    """No snapshot row, staged file or temporary file remains."""
    assert c.get(f"{API}/snapshots").json() == []
    assert os.listdir(root / "staging") == [] and os.listdir(root / "tmp") == []


# --- Service and adapters ----------------------------------------------------------------------

def test_sv01_health(api):
    r = api.get(f"{API}/health")
    assert r.status_code == 200
    assert r.json() == {"status": "OK", "api_version": service.__version__,
                        "core_version": core.__version__, "data_version": data.__version__}


def test_sv02_adapters(api):
    """Every registered adapter is listed, sorted, as it declares itself (AC-32)."""
    r = api.get(f"{API}/adapters")
    assert r.status_code == 200
    assert [info["name"] for info in r.json()] == adapters.known()
    for info in r.json():
        adapter = adapters.get(info["name"])
        assert info["version"] == adapter.version
        assert [p["name"] for p in info["params"]] == list(adapter.param_defaults)
        types = {s["name"]: s["type"] for s in info["settings"]}
        assert {k: types[k] for k in ("n_folds", "strata", "hypotheses", "prices")} == {
            "n_folds": "int|null", "strata": "str|null", "hypotheses": "list",
            "prices": "object"}
        assert api.get(f"{API}/adapters/{info['name']}").json() == info


def test_sv03_unknown_adapter(api):
    problem(api.get(f"{API}/adapters/rna"), 404, "NOT_FOUND")


def test_analysis_settings_are_the_settable_spec_fields():
    settable = [f.name for f in dataclasses.fields(AnalysisSpec) if f.name not in specs.DERIVED]
    assert list(m.AnalysisSettings.model_fields) == settable


# --- Datasets ----------------------------------------------------------------------------------

def test_ds01_register_tiny_ribo(api, tiny):
    snap = snapshot(api, os.path.dirname(tiny), label="tiny")
    r = api.post(f"{API}/datasets", json={"snapshot_id": snap["id"], "label": "first"})
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["id"].startswith("ds_") and len(d["id"]) == 15
    assert (d["dataset_id"], d["label"]) == ("tiny_ribo", "first")
    assert d["snapshot"] == {"id": snap["id"], "origin": "UPLOAD", "label": "tiny"}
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
    id = stage(api, os.path.dirname(bad))
    body = problem(api.post(f"{API}/snapshots/{id}/commit"), 422, "MANIFEST_INVALID")
    assert any("rna" in p for p in body["problems"])
    snap = api.get(f"{API}/snapshots/{id}").json()
    assert (snap["status"], snap["error"]) == ("PENDING", body)

    repeated = di.tiny_ribo(str(tmp_path / "repeated"))
    with open(os.path.join(os.path.dirname(repeated), "r1.tsv"), "a", encoding="utf-8") as fh:
        fh.write("t1\t3\t2\n")
    body = problem(_register(api, repeated), 422, "READER_ERROR")
    (line,) = body["problems"]
    assert "r1.tsv" in line and "line 8" in line


def test_register_needs_a_committed_snapshot(api, tiny):
    problem(api.post(f"{API}/datasets", json={"snapshot_id": "snap_0000000000000000"}), 404,
            "NOT_FOUND")
    pending = api.post(f"{API}/snapshots").json()
    problem(api.post(f"{API}/datasets", json={"snapshot_id": pending["id"]}), 409,
            "SNAPSHOT_NOT_COMMITTED")
    body = problem(api.post(f"{API}/datasets", json={"manifest_path": tiny}), 422,
                   "REQUEST_INVALID")
    assert body["problems"] == ["snapshot_id: Field required",
                                "manifest_path: Extra inputs are not permitted"]


def test_ds03_upload_matches_registration(api, tiny):
    by_snapshot = _register(api, tiny).json()
    r = api.post(f"{API}/datasets/upload", files=upload_files(os.path.dirname(tiny)))
    assert r.status_code == 201, r.text
    up = r.json()
    assert up["snapshot"]["origin"] == "UPLOAD" and up["id"] != by_snapshot["id"]
    assert up["snapshot"]["id"] != by_snapshot["snapshot"]["id"]
    assert (up["fingerprint"], up["dataset_hash"]) == (by_snapshot["fingerprint"],
                                                       by_snapshot["dataset_hash"])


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
    body = problem(api.post(f"{API}/datasets/upload", files=parts), 422, "UPLOAD_INVALID")
    assert any(repr(bad) in p for p in body["problems"])
    _left_nothing(api, tmp_path / "data_root")


def test_ds04_upload_needs_a_root_manifest(api, tiny, tmp_path):
    parts = [(f, (("sub/" + n) if n == "manifest.toml" else n, b))
             for f, (n, b) in upload_files(os.path.dirname(tiny))]
    body = problem(api.post(f"{API}/datasets/upload", files=parts), 422, "UPLOAD_INVALID")
    assert body["problems"] == ["no manifest.toml at the root of the upload"]
    _left_nothing(api, tmp_path / "data_root")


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
    assert err.value.problems == (
        "'a.tsv' is given more than once (names that differ only in case are the same)",
        "'b/c.tsv' is given more than once (names that differ only in case are the same)")
    assert service_app.upload_paths(["manifest.toml", r"b\c.tsv"]) == ["manifest.toml", "b/c.tsv"]


def test_ds04_upload_over_the_limit(tiny, tmp_path):
    with client(str(tmp_path / "data_root"), max_snapshot_mb=0.0001) as c:
        r = c.post(f"{API}/datasets/upload", files=upload_files(os.path.dirname(tiny)))
        problem(r, 413, "UPLOAD_TOO_LARGE")
        _left_nothing(c, tmp_path / "data_root")


def test_ds04_failed_build_leaves_nothing(api, tmp_path):
    folder = os.path.dirname(di.tiny_ribo(str(tmp_path / "rna"),
                                          di.TINY_MANIFEST.replace('"ribo"', '"rna"')))
    r = api.post(f"{API}/datasets/upload", files=upload_files(folder))
    problem(r, 422, "MANIFEST_INVALID")
    _left_nothing(api, tmp_path / "data_root")


def test_ds05_get_and_delete_keeps_the_snapshot(api, tiny):
    problem(api.get(f"{API}/datasets/ds_000000000000"), 404, "NOT_FOUND")
    d = api.post(f"{API}/datasets/upload", files=upload_files(os.path.dirname(tiny))).json()
    assert api.delete(f"{API}/datasets/{d['id']}").status_code == 204
    problem(api.get(f"{API}/datasets/{d['id']}"), 404, "NOT_FOUND")
    problem(api.delete(f"{API}/datasets/{d['id']}"), 404, "NOT_FOUND")
    assert api.get(f"{API}/snapshots/{d['snapshot']['id']}").json()["status"] == "COMMITTED"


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
    body = problem(_preview(api, d["id"], {"hypotheses": ["XYZ"]}), 422, "INVALID_SPEC")
    assert "XYZ" in body["detail"]
    body = problem(_preview(api, d["id"], {"n_permutations": 9}), 422, "REQUEST_INVALID")
    assert body["problems"] == ["n_permutations: Extra inputs are not permitted"]
    problem(_preview(api, d["id"], {"alpha": 2}), 422, "INVALID_SPEC")
    problem(_preview(api, d["id"], {"alpha": None}), 422, "REQUEST_INVALID")
    problem(_preview(api, "ds_000000000000", {}), 404, "NOT_FOUND")


def test_pv_settings_override_the_manifest(api, tiny):
    d = _register(api, tiny).json()
    (s,) = _preview(api, d["id"], {"n_perm": 7, "strata": None}).json()["specs"]
    assert (s["spec"]["n_perm"], s["spec"]["n_boot"]) == (7, 5)
    assert s["strata"] == "dist"                    # the catalog's stratum wins (SP order)


def test_config_is_validated():
    with pytest.raises(ValueError, match="executor"):
        ServiceConfig(executor="thread")
    with pytest.raises(ValueError, match="max_concurrent_runs"):
        ServiceConfig(max_concurrent_runs=0)
    with pytest.raises(ValueError, match="keep_pull_snapshots must be >= 1; max_file_mb must "
                                         "be > 0; staging_ttl_hours must be > 0"):
        ServiceConfig(keep_pull_snapshots=0, max_file_mb=0, staging_ttl_hours=-1)


def test_config_defaults_come_from_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_ROOT", str(tmp_path / "root"))
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u@h/d")
    monkeypatch.delenv("ADAPTER_HOME", raising=False)
    config = ServiceConfig()
    assert (config.data_root, config.database_url) == (str(tmp_path / "root"),
                                                       "postgresql+psycopg://u@h/d")
    assert config.resolved_adapter_home() == str(tmp_path / "root" / "adapters")
    monkeypatch.setenv("ADAPTER_HOME", str(tmp_path / "home"))
    assert ServiceConfig().resolved_adapter_home() == str(tmp_path / "home")
    assert ServiceConfig(adapter_home="x").resolved_adapter_home() == "x"
    assert "postgresql" not in repr(config)             # the URL may hold a password


def test_cli_options():
    assert parse_args([]) == ServiceConfig()
    config = parse_args(["--port", "9000", "--executor", "inline",
                         "--cors-origin", "http://a", "--cors-origin", "http://b",
                         "--max-snapshot-mb", "1.5", "--max-concurrent-runs", "2",
                         "--data-root", "root", "--database-url", "postgresql+psycopg://x/y",
                         "--max-file-mb", "0.5", "--keep-pull-snapshots", "3",
                         "--no-verify-blobs", "--allow-private-hosts", "--allow-insecure-http"])
    assert (config.port, config.executor, config.cors_origins, config.max_snapshot_mb,
            config.max_concurrent_runs, config.data_root, config.database_url,
            config.max_file_mb, config.keep_pull_snapshots, config.verify_blobs,
            config.allow_private_hosts, config.allow_insecure_http) == (
        9000, "inline", ("http://a", "http://b"), 1.5, 2, "root", "postgresql+psycopg://x/y",
        0.5, 3, False, True, True)
    for removed in (["--no-local-paths"], ["--max-upload-mb", "1"]):
        with pytest.raises(SystemExit):
            parse_args(removed)
