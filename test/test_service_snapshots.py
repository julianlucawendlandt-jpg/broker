"""Snapshots through the service (docs/STORAGE.md): the upload routes (S5 to S7), recovery and
expiry at the service level (S10, S11), and registering datasets from snapshots (D1 to D6)."""
from __future__ import annotations

import os
import threading
import time
from datetime import timedelta

import pytest
from sqlalchemy import update

import data_inputs as di
import storage_helpers
from data import assemble, manifest, store
from service_helpers import API, client, folder_files, problem, register, snapshot, stage
from storage import db
from storage.errors import RootLocked

WAIT = 30.0


@pytest.fixture
def tiny(tmp_path):
    return di.tiny_ribo(str(tmp_path / "tiny"))


@pytest.fixture
def root(tmp_path):
    return tmp_path / "data_root"


@pytest.fixture
def api(root):
    with client(str(root)) as c:
        yield c


def runtime(c):
    return c.app.state.runtime


# --- Upload routes (S5 to S7) ------------------------------------------------------------------

def test_s5_upload_round_trip(api, tmp_path):
    text = di.TINY_MANIFEST.replace('path = "r1.tsv"', 'path = "counts/deep/r1.tsv"')
    folder = os.path.dirname(di.tiny_ribo(str(tmp_path / "nested"), text))
    os.makedirs(os.path.join(folder, "counts", "deep"))
    os.replace(os.path.join(folder, "r1.tsv"), os.path.join(folder, "counts", "deep", "r1.tsv"))
    with open(os.path.join(folder, "notes.txt"), "w", encoding="utf-8") as fh:
        fh.write("not declared")
    id = stage(api, folder, label="nested")
    pending = api.get(f"{API}/snapshots/{id}").json()
    files = dict(folder_files(folder))
    assert (pending["status"], pending["n_files"], pending["total_bytes"]) == (
        "PENDING", len(files), sum(len(b) for b in files.values()))
    assert api.get(f"{API}/snapshots/{id}/files").json() == [
        {"relpath": rel, "size": len(b), "digest": None, "declared": None}
        for rel, b in sorted(files.items())]

    snap = api.post(f"{API}/snapshots/{id}/commit").json()
    assert (snap["status"], snap["origin"], snap["label"], snap["manifest_dataset"],
            snap["manifest_adapter"], snap["expires_at"], snap["error"]) == (
        "COMMITTED", "UPLOAD", "nested", "tiny_ribo", "ribo", None, None)
    assert [w["code"] for w in snap["warnings"]] == ["UNDECLARED_FILES"]
    assert "notes.txt" in snap["warnings"][0]["message"]
    listed = api.get(f"{API}/snapshots/{id}/files").json()
    for entry in listed:
        assert entry["digest"] == manifest.file_digest(os.path.join(folder, entry["relpath"]))
        assert entry["declared"] is (entry["relpath"] != "notes.txt")
        r = api.get(f"{API}/snapshots/{id}/files/{entry['relpath']}")
        assert r.status_code == 200
        assert r.content == files[entry["relpath"]]
        assert r.headers["etag"] == f'"{entry["digest"]}"'
        assert r.headers["content-disposition"].startswith("attachment; filename*=UTF-8''")
    assert api.get(f"{API}/snapshots", params={"status": "COMMITTED"}).json() == [snap]
    assert api.get(f"{API}/snapshots", params={"origin": "PULL"}).json() == []


def test_s5_staging_replaces_and_removes_files(api, root):
    id = api.post(f"{API}/snapshots").json()["id"]
    assert api.put(f"{API}/snapshots/{id}/files/a.txt", content=b"one").json() == {
        "relpath": "a.txt", "size": 3, "digest": None, "declared": None}
    assert api.put(f"{API}/snapshots/{id}/files/a.txt", content=b"three").json()["size"] == 5
    assert api.get(f"{API}/snapshots/{id}").json()["total_bytes"] == 5
    assert api.delete(f"{API}/snapshots/{id}/files/a.txt").status_code == 204
    problem(api.delete(f"{API}/snapshots/{id}/files/a.txt"), 404, "NOT_FOUND")
    # httpx would resolve a literal "..", so it is sent percent-encoded
    body = problem(api.put(f"{API}/snapshots/{id}/files/a/%2E%2E/b.txt", content=b"x"), 422,
                   "UPLOAD_INVALID")
    assert body["problems"] == ["'a/../b.txt' has an empty, '.' or '..' segment"]
    body = problem(api.put(f"{API}/snapshots/{id}/files/aux.txt", content=b"x"), 422,
                   "UPLOAD_INVALID")
    assert body["problems"] == ["'aux.txt' has a segment named like a Windows device (CON, "
                                "NUL, ...)"]
    problem(api.get(f"{API}/snapshots/{id}/files/a.txt"), 409, "SNAPSHOT_NOT_COMMITTED")
    body = problem(api.post(f"{API}/snapshots/{id}/commit"), 422, "UPLOAD_INVALID")
    assert body["problems"] == ["no manifest.toml at the root of the snapshot"]
    assert api.delete(f"{API}/snapshots/{id}").status_code == 204
    problem(api.get(f"{API}/snapshots/{id}"), 404, "NOT_FOUND")
    assert os.listdir(root / "staging") == [] and os.listdir(root / "tmp") == []


def test_s6_a_failed_check_can_be_fixed(api, tmp_path):
    bad = di.tiny_ribo(str(tmp_path / "bad"),
                       di.TINY_MANIFEST.replace('path = "r1.tsv"', 'path = "gone.tsv"'))
    id = stage(api, os.path.dirname(bad))
    body = problem(api.post(f"{API}/snapshots/{id}/commit"), 422, "MANIFEST_INVALID")
    assert any("gone.tsv" in p for p in body["problems"])
    assert str(tmp_path) not in body["detail"] + "".join(body["problems"])
    snap = api.get(f"{API}/snapshots/{id}").json()
    assert (snap["status"], snap["error"]["code"]) == ("PENDING", "MANIFEST_INVALID")
    with open(os.path.join(os.path.dirname(bad), "r1.tsv"), "rb") as fh:
        api.put(f"{API}/snapshots/{id}/files/gone.tsv", content=fh.read())
    fixed = api.post(f"{API}/snapshots/{id}/commit").json()
    assert (fixed["status"], fixed["error"]) == ("COMMITTED", None)
    problem(api.post(f"{API}/snapshots/{id}/commit"), 409, "CONFLICT")


def test_s6_a_manifest_cannot_declare_files_outside_the_snapshot(api, tmp_path):
    outside = tmp_path / "outside.tsv"
    outside.write_text("t1\t1\t1\n", encoding="utf-8")
    text = di.TINY_MANIFEST.replace('path = "r1.tsv"', 'path = "../outside.tsv"')
    folder = os.path.dirname(di.tiny_ribo(str(tmp_path / "escape"), text))
    body = problem(api.post(f"{API}/snapshots/{stage(api, folder)}/commit"), 422,
                   "MANIFEST_INVALID")
    assert body["problems"] == [
        "the manifest declares '../outside.tsv', which is not a file of the snapshot"]


def test_s7_limits(root, tiny):
    with client(str(root), max_file_mb=0.001, max_snapshot_mb=0.0015) as c:
        id = c.post(f"{API}/snapshots").json()["id"]
        big = b"x" * 1100
        body = problem(c.put(f"{API}/snapshots/{id}/files/big.bin", content=big), 413,
                       "UPLOAD_TOO_LARGE")
        assert "the file 'big.bin'" in body["detail"]
        assert os.listdir(root / "tmp") == []                # refused before reading
        assert c.put(f"{API}/snapshots/{id}/files/a.bin", content=b"a" * 1000).status_code == 200
        problem(c.put(f"{API}/snapshots/{id}/files/b.bin", content=b"b" * 1000), 413,
                "UPLOAD_TOO_LARGE")
        assert [f["relpath"] for f in c.get(f"{API}/snapshots/{id}/files").json()] == ["a.bin"]
        assert os.listdir(root / "tmp") == []


def test_s7_no_file_changes_once_a_commit_started(api, tiny):
    id = stage(api, os.path.dirname(tiny))
    reached, release = threading.Event(), threading.Event()

    def pause(name: str) -> None:
        if name == "blobs_moved":
            reached.set()
            assert release.wait(WAIT)

    runtime(api).snapshots.store.checkpoint = pause
    committed = {}
    worker = threading.Thread(target=lambda: committed.update(
        r=api.post(f"{API}/snapshots/{id}/commit")))
    worker.start()
    try:
        assert reached.wait(WAIT)
        assert api.get(f"{API}/snapshots/{id}").json()["status"] == "COMMITTING"
        problem(api.put(f"{API}/snapshots/{id}/files/late.txt", content=b"x"), 409, "CONFLICT")
        problem(api.delete(f"{API}/snapshots/{id}/files/r1.tsv"), 409, "CONFLICT")
        problem(api.delete(f"{API}/snapshots/{id}"), 409, "CONFLICT")
    finally:
        release.set()
        worker.join(WAIT)
    assert committed["r"].json()["status"] == "COMMITTED"
    problem(api.put(f"{API}/snapshots/{id}/files/late.txt", content=b"x"), 409, "CONFLICT")


# --- Recovery and expiry (S10, S11) ------------------------------------------------------------

def test_s10_a_commit_interrupted_by_a_stop_fails_at_start(root, tiny):
    with client(str(root)) as c:
        id = stage(c, os.path.dirname(tiny))
    with storage_helpers.engine().begin() as conn:
        conn.execute(update(db.snapshot).where(db.snapshot.c.id == id)
                     .values(status="COMMITTING"))
    with client(str(root)) as c:
        snap = c.get(f"{API}/snapshots/{id}").json()
        assert (snap["status"], snap["error"]["code"]) == ("FAILED", "COMMIT_INTERRUPTED")
        assert not os.path.exists(root / "staging" / id)
        assert c.delete(f"{API}/snapshots/{id}").status_code == 204


def test_s11_an_upload_expires(api, root, tiny):
    id = stage(api, os.path.dirname(tiny))
    with storage_helpers.engine().begin() as conn:
        conn.execute(update(db.snapshot).where(db.snapshot.c.id == id)
                     .values(expires_at=db.utcnow() - timedelta(seconds=1)))
    runtime(api).janitor.run_once()
    snap = api.get(f"{API}/snapshots/{id}").json()
    assert (snap["status"], snap["error"]["code"], snap["error"]["status"]) == (
        "FAILED", "EXPIRED", 410)
    assert not os.path.exists(root / "staging" / id)


def test_a_second_service_on_the_root_is_refused(root):
    with client(str(root)), pytest.raises(RootLocked), client(str(root)):
        pass


# --- Registering (D1 to D6) --------------------------------------------------------------------

def test_d1_same_dataset_as_the_folder(api, tiny):
    d = register(api, tiny).json()
    loaded = manifest.load(tiny)
    built = assemble.build(loaded)
    assert (d["fingerprint"], d["dataset_hash"]) == (loaded.fingerprint,
                                                     built.dataset.content_hash)


def test_d2_restart_keeps_snapshots_and_rebuilds_from_the_cache(root, tiny, monkeypatch):
    with client(str(root)) as c:
        first = register(c, tiny).json()
    id = first["snapshot"]["id"]

    def no_build(*args, **kwargs):
        raise AssertionError("the adapter ran")

    monkeypatch.setattr(assemble, "build", no_build)
    with client(str(root)) as c:
        assert c.get(f"{API}/datasets").json() == []
        assert [s["id"] for s in c.get(f"{API}/snapshots").json()] == [id]
        again = c.post(f"{API}/datasets", json={"snapshot_id": id})
        assert again.status_code == 201, again.text
        assert again.json()["dataset_hash"] == first["dataset_hash"]
        (entry,) = [c.app.state.registry.get_dataset(again.json()["id"])]
        assert entry.build_hit


def test_d3_errors_name_the_snapshot_not_the_server_path(api, root, tmp_path):
    repeated = di.tiny_ribo(str(tmp_path / "repeated"))
    with open(os.path.join(os.path.dirname(repeated), "r1.tsv"), "a", encoding="utf-8") as fh:
        fh.write("t1\t3\t2\n")
    snap = snapshot(api, os.path.dirname(repeated))
    body = problem(api.post(f"{API}/datasets", json={"snapshot_id": snap["id"]}), 422,
                   "READER_ERROR")
    text = body["detail"] + "".join(body["problems"])
    assert f"snapshot:{snap['id']}/r1.tsv" in text
    for server_path in (str(root), os.path.realpath(root), str(tmp_path)):
        assert server_path not in text
    assert os.listdir(root / "work") == []


def test_d4_the_one_call_upload(api, root, tiny, tmp_path):
    r = api.post(f"{API}/datasets/upload",
                 files=[("files", (rel, b)) for rel, b in folder_files(os.path.dirname(tiny))])
    assert r.status_code == 201, r.text
    assert api.get(f"{API}/snapshots/{r.json()['snapshot']['id']}").json()["status"] == \
        "COMMITTED"
    repeated = di.tiny_ribo(str(tmp_path / "repeated"))
    with open(os.path.join(os.path.dirname(repeated), "r1.tsv"), "a", encoding="utf-8") as fh:
        fh.write("t1\t3\t2\n")
    failed = api.post(f"{API}/datasets/upload", files=[
        ("files", (rel, b)) for rel, b in folder_files(os.path.dirname(repeated))])
    problem(failed, 422, "READER_ERROR")
    assert [s["id"] for s in api.get(f"{API}/snapshots").json()] == [r.json()["snapshot"]["id"]]
    assert os.listdir(root / "staging") == []


def test_d5_concurrent_registrations_build_once(api, tiny, monkeypatch):
    snap = snapshot(api, os.path.dirname(tiny))
    real, calls = assemble.build, []

    def slow_build(loaded, selection=None):
        calls.append(1)
        time.sleep(0.5)
        return real(loaded, selection)

    monkeypatch.setattr(assemble, "build", slow_build)
    results = []
    threads = [threading.Thread(target=lambda: results.append(
        api.post(f"{API}/datasets", json={"snapshot_id": snap["id"]}))) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(WAIT)
    assert sorted(r.status_code for r in results) == [201, 201]
    assert len(calls) == 1
    assert results[0].json()["dataset_hash"] == results[1].json()["dataset_hash"]


def test_d5_store_writers_never_share_a_temporary_file(tiny, tmp_path, monkeypatch):
    loaded = manifest.load(tiny)
    result = assemble.build(loaded)
    real, sources, errors = os.replace, [], []
    barrier, renames = threading.Barrier(2), threading.Lock()

    def recording(src, dst):
        if str(dst).endswith(store.DATASET_FILE):
            sources.append(str(src))
            barrier.wait(WAIT)                  # both writers hold a written temporary file
        with renames:                           # Windows refuses two renames onto one target
            return real(src, dst)

    def save():
        try:
            store.save(result, "k", str(tmp_path / "cache"))
        except BaseException as exc:            # noqa: BLE001 - reported below
            errors.append(exc)

    monkeypatch.setattr(os, "replace", recording)
    threads = [threading.Thread(target=save) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(WAIT)
    target = str(tmp_path / "cache" / "k" / store.DATASET_FILE)
    assert errors == []
    assert len(set(sources)) == 2 and target + ".tmp" not in sources
    assert store.load("k", str(tmp_path / "cache")).dataset.content_hash == \
        result.dataset.content_hash
    assert sorted(os.listdir(tmp_path / "cache" / "k")) == [store.BUILD_FILE, store.DATASET_FILE]


def test_d6_deletion_rules(api, root, tiny):
    d = register(api, tiny).json()
    id = d["snapshot"]["id"]
    assert os.listdir(root / "builds" / id)                    # its build cache
    body = problem(api.delete(f"{API}/snapshots/{id}"), 409, "SNAPSHOT_IN_USE")
    assert d["id"] in body["detail"]
    assert api.delete(f"{API}/datasets/{d['id']}").status_code == 204
    assert api.get(f"{API}/snapshots/{id}").json()["status"] == "COMMITTED"
    registry = api.app.state.registry
    registry.begin_registration(id)
    try:
        body = problem(api.delete(f"{API}/snapshots/{id}"), 409, "SNAPSHOT_IN_USE")
        assert "a registration in progress" in body["detail"]
    finally:
        registry.end_registration(id)
    assert api.delete(f"{API}/snapshots/{id}").status_code == 204
    assert not os.path.exists(root / "builds" / id)
    problem(api.post(f"{API}/datasets", json={"snapshot_id": id}), 404, "NOT_FOUND")
