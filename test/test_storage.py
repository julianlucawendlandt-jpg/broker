"""The storage package (docs/STORAGE.md): S1 to S11 at the level of `storage`, plus the
migration, relative paths, the root lock and the source and pull rows. The service routes on top
of them are tested in test_service_snapshots.py."""
from __future__ import annotations

import os
import pickle
import stat
import threading

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

import storage
import storage_helpers as sh
from data import manifest
from data.contracts import ManifestError
from storage import blobs as blobmod
from storage import db, gc, paths
from storage.blobs import BlobInfo, LocalBlobStore
from storage.locks import RootLock
from storage.pulls import PullStore, SourceStore
from storage.snapshots import CheckResult, SnapshotStore

MANIFEST = ('[dataset]\nid = "d"\nadapter = "workflow_runs"\n\n[[replicates]]\nid = "runs"\n'
            'kind = "INDEPENDENT"\nfiles = [{ path = "data/runs.jsonl" }]\n')
LIMIT = 1 << 30


def check(folder: str) -> CheckResult:
    """The service's check without the adapter registry: manifest.load, digests by relpath."""
    loaded = manifest.load(os.path.join(folder, "manifest.toml"),
                           known_adapters=["workflow_runs"])
    return CheckResult(declared=dict(loaded.digests), dataset=loaded.dataset_id,
                       adapter=loaded.adapter)


@pytest.fixture
def root(tmp_path):
    return paths.check(str(tmp_path / "data"))


@pytest.fixture
def store(root):
    return SnapshotStore(sh.engine(), root, LocalBlobStore(root))


def tmp_file(root: paths.DataRoot, data: bytes) -> str:
    path = os.path.join(root.tmp, f"t-{os.urandom(6).hex()}")
    with open(path, "wb") as fh:
        fh.write(data)
    return path


def stage(store: SnapshotStore, id: str, files: dict[str, bytes], origin: str = "UPLOAD"):
    for rel, data in files.items():
        store.stage_file(id, rel, tmp_file(store.root, data), LIMIT, origin=origin)


def committed(store: SnapshotStore, files: dict[str, bytes] | None = None, **create):
    snap = store.create(origin=create.pop("origin", "UPLOAD"), **create)
    stage(store, snap.id, files or {"manifest.toml": MANIFEST.encode(),
                                    "data/runs.jsonl": b'{"run": 1}\n'}, origin=snap.origin)
    return store.commit(snap.id, check).snapshot


# --- S1 to S4: digests, blobs, relative paths, the data root ------------------------------------

@pytest.mark.parametrize("size", [0, 1, 1 << 20, (1 << 20) + 1])
def test_s1_digest_parity(tmp_path, size):
    path = tmp_path / "f"
    path.write_bytes(os.urandom(size))
    assert blobmod.file_digest(str(path)) == manifest.file_digest(str(path))
    assert blobmod.file_info(str(path)) == BlobInfo(manifest.file_digest(str(path)), size)


def test_s2_blobs_are_written_once(root):
    blobs = LocalBlobStore(root)
    first = blobs.put_file("default", tmp_file(root, b"same"), move=True)
    path = root.blob("default", first.digest)
    before = os.stat(path)
    again = blobs.put_file("default", tmp_file(root, b"same"), move=True)
    src = tmp_file(root, b"same")
    copy = blobs.put_file("default", src, move=False)
    assert os.path.exists(src)                           # a copy leaves its source
    os.remove(src)
    assert first == again == copy == BlobInfo(manifest.file_digest(path), 4)
    assert os.stat(path).st_mtime_ns == before.st_mtime_ns
    assert not os.stat(path).st_mode & stat.S_IWUSR
    if os.name == "posix":
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o444
    assert [d for _, d, _ in blobs.scan()] == [first.digest]
    assert os.listdir(root.tmp) == []
    with pytest.raises(storage.TooLarge):
        blobs.put_stream("default", [b"12345"], max_bytes=4)
    assert os.listdir(root.tmp) == []


def test_s2_a_corrupted_blob_is_detected_on_copy(root, tmp_path):
    blobs = LocalBlobStore(root)
    info = blobs.put_file("default", tmp_file(root, b"original"), move=True)
    path = root.blob("default", info.digest)
    paths.make_writable(path)
    with open(path, "wb") as fh:
        fh.write(b"tampered")                   # same size, other bytes
    target = str(tmp_path / "out" / "f")
    with pytest.raises(storage.BlobCorrupted) as err:
        blobs.copy_to("default", info.digest, info.size, target)
    assert (err.value.expected_size, err.value.actual_size) == (8, 8)
    assert not os.path.exists(target) and os.listdir(tmp_path / "out") == []
    LocalBlobStore(root, verify=False).copy_to("default", info.digest, info.size, target)
    with pytest.raises(storage.BlobCorrupted):     # the size is checked even without verify
        LocalBlobStore(root, verify=False).copy_to("default", info.digest, 9, target + "2")
    with pytest.raises(storage.BlobMissing):
        blobs.open("default", "0" * 32)


@pytest.mark.parametrize("name, problem", [
    ("", "a file has no name"),
    ("/abs.tsv", "'/abs.tsv' is not a relative path"),
    (r"C:\abs.tsv", r"'C:\\abs.tsv' is not a relative path"),
    (r"\\host\share.tsv", r"'\\\\host\\share.tsv' is not a relative path"),
    ("a//b", "'a//b' has an empty, '.' or '..' segment"),
    ("a/./b", "'a/./b' has an empty, '.' or '..' segment"),
    ("../b", "'../b' has an empty, '.' or '..' segment"),
    ("a\x00b", "'a\\x00b' has a control character"),
    ("a\x7fb", "'a\\x7fb' has a control character"),
    ("a /b", "'a /b' has a segment ending in a space or '.'"),
    ("a./b", "'a./b' has a segment ending in a space or '.'"),
    ("x/nul.txt", "'x/nul.txt' has a segment named like a Windows device (CON, NUL, ...)"),
    ("a?b", "'a?b' has one of the characters \"*<>?|"),
    ("a" * 256, f"{'a' * 256!r} has a segment over 255 bytes"),
    ("/".join(["a" * 250] * 5), f"{'/'.join(['a' * 250] * 5)!r} is over 1024 bytes"),
    ("/".join(["a"] * 33), f"{'/'.join(['a'] * 33)!r} is deeper than 32 segments"),
])
def test_s3_relpath_rules(name, problem):
    with pytest.raises(storage.RelpathError) as err:
        paths.check_relpaths([name])
    assert err.value.problems == (problem,)


def test_s3_every_problem_is_listed_and_case_duplicates_are_refused():
    with pytest.raises(storage.RelpathError) as err:
        paths.check_relpaths(["manifest.toml", "a.tsv", "A.tsv", r"b\c.tsv", "b/c.tsv", "x/../y"])
    assert err.value.problems == (
        "'x/../y' has an empty, '.' or '..' segment",
        "'a.tsv' is given more than once (names that differ only in case are the same)",
        "'b/c.tsv' is given more than once (names that differ only in case are the same)")
    assert paths.check_relpaths(["manifest.toml", r"b\c.tsv", "é/ü.tsv"]) == [
        "manifest.toml", "b/c.tsv", "é/ü.tsv"]
    assert pickle.loads(pickle.dumps(err.value)).problems == err.value.problems


def test_s4_data_root_refusals(tmp_path):
    root = tmp_path / "root"
    paths.check(str(root))
    assert (root / ".layout").read_text() == '{"layout": 1}\n'
    assert sorted(os.listdir(root)) == sorted([".layout", *paths.DIRECTORIES])
    paths.check(str(root))                                  # idempotent
    (root / ".layout").write_text('{"layout": 2}')
    with pytest.raises(storage.LayoutError, match="layout 1"):
        paths.check(str(root))
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "x").write_text("x")
    with pytest.raises(storage.LayoutError, match="not empty"):
        paths.check(str(foreign))
    (tmp_path / "file").write_text("x")
    with pytest.raises(storage.LayoutError, match="not a directory"):
        paths.check(str(tmp_path / "file"))


def test_s4_two_devices_are_refused(tmp_path, monkeypatch):
    root = paths.check(str(tmp_path / "root"))
    real = os.stat

    def stat_(path, *args, **kwargs):
        result = real(path, *args, **kwargs)
        if os.path.basename(str(path)) == "blobs":
            return os.stat_result((*result[:2], result.st_dev + 1, *result[3:]))
        return result

    monkeypatch.setattr(os, "stat", stat_)
    with pytest.raises(storage.LayoutError, match="one filesystem"):
        paths.check(root.path)


def test_s4_a_second_lock_holder_is_refused(root):
    with RootLock(root.lock_file), pytest.raises(storage.RootLocked, match="another process"):
        RootLock(root.lock_file).acquire()
    with RootLock(root.lock_file):           # released at the end of the block
        pass


# --- The database ------------------------------------------------------------------------------

def test_the_migration_creates_exactly_the_tables():
    with sh.engine().connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn), db.metadata) == []
    db.migrate(sh.database_url())                 # a second migration changes nothing


def test_status_changes_are_compare_and_set(store):
    snap = store.create(origin="UPLOAD")
    with sh.engine().begin() as conn:
        assert db.cas(conn, db.snapshot, snap.id, "PENDING", "FAILED")
        assert not db.cas(conn, db.snapshot, snap.id, "PENDING", "FAILED")
    with pytest.raises(IntegrityError, match="snapshot_files"), sh.engine().begin() as conn:
        conn.execute(update(db.snapshot).values(status="COMMITTED"))    # COMMITTED needs files


# --- S5 to S8: upload round trip, failed checks, limits, deduplication -------------------------

def test_s5_round_trip(store, root):
    files = {"manifest.toml": MANIFEST.encode(), "data/runs.jsonl": b'{"run": 1}\n',
             "notes/extra.txt": b"kept"}
    snap = store.create(origin="UPLOAD", label="first")
    assert snap.status == "PENDING" and snap.n_files == 0
    stage(store, snap.id, files)
    assert store.get(snap.id).n_files == 3
    done = store.commit(snap.id, check)
    s = done.snapshot
    assert not done.unchanged and s.status == "COMMITTED"
    assert (s.manifest_dataset, s.manifest_adapter, s.n_files, s.total_bytes) == (
        "d", "workflow_runs", 3, sum(len(b) for b in files.values()))
    for rel, data in files.items():
        entry = s.files[rel]
        fh, _ = store.open_file(s.id, rel)
        with fh:
            assert fh.read() == data
        assert entry["size"] == len(data)
        assert entry["digest"] == manifest.file_digest(root.blob("default", entry["digest"]))
    assert {r: e["declared"] for r, e in s.files.items()} == {
        "manifest.toml": True, "data/runs.jsonl": True, "notes/extra.txt": False}
    assert s.undeclared() == ["notes/extra.txt"]
    assert not os.path.exists(root.staging_dir(s.id))
    with store.materialize(s.id) as folder:
        assert sorted(os.listdir(folder)) == ["data", "manifest.toml"]       # declared only
        assert manifest.load(os.path.join(folder, "manifest.toml"),
                             known_adapters=["workflow_runs"]).digests == {
            "data/runs.jsonl": s.files["data/runs.jsonl"]["digest"]}
    assert not os.path.exists(folder)


def test_s6_a_failed_check_returns_the_snapshot_to_pending(store):
    snap = store.create(origin="UPLOAD")
    stage(store, snap.id, {"manifest.toml": MANIFEST.encode()})
    with pytest.raises(storage.StatusConflict):
        store.materialize(snap.id).__enter__()
    with pytest.raises(ManifestError, match="missing file"):
        store.commit(snap.id, check)
    failed = store.get(snap.id)
    assert failed.status == "PENDING" and "missing file" in failed.error["detail"]
    stage(store, snap.id, {"data/runs.jsonl": b"{}\n"})
    assert store.commit(snap.id, check).snapshot.status == "COMMITTED"
    assert store.get(snap.id).error is None


def test_s6_no_manifest_and_files_outside_the_snapshot(store):
    snap = store.create(origin="UPLOAD")
    stage(store, snap.id, {"runs.jsonl": b"{}"})
    with pytest.raises(storage.SnapshotInvalid, match="no manifest.toml"):
        store.commit(snap.id, check)
    assert store.get(snap.id).status == "PENDING"

    def outside(folder):
        return CheckResult(declared={"../x": "0" * 32}, dataset="d", adapter="a")

    stage(store, snap.id, {"manifest.toml": b""})
    with pytest.raises(storage.SnapshotInvalid, match="not a file of the snapshot"):
        store.commit(snap.id, outside)


def test_s7_limits_and_races(store, root):
    snap = store.create(origin="UPLOAD")
    store.stage_file(snap.id, "a", tmp_file(root, b"12345"), 8)
    with pytest.raises(storage.TooLarge):
        store.stage_file(snap.id, "b", tmp_file(root, b"1234"), 8)
    store.stage_file(snap.id, "a", tmp_file(root, b"1234567"), 8)       # a replacement fits
    assert store.staged_files(snap.id) == {"a": 7}                     # earlier files stay
    with pytest.raises(storage.RelpathError, match="differ only in case"):
        store.stage_file(snap.id, "A", tmp_file(root, b"x"), 8)
    with pytest.raises(storage.RelpathError, match="folder"):
        store.stage_file(snap.id, "a/b", tmp_file(root, b"x"), 8)
    with pytest.raises(storage.StatusConflict, match="from uploads"):
        store.stage_file(snap.id, "c", tmp_file(root, b"x"), 8, origin="PULL")
    entered = threading.Event()

    def blocking_check(folder):
        entered.set()
        with pytest.raises(storage.StatusConflict, match="COMMITTING"):
            store.stage_file(snap.id, "late", tmp_file(root, b"x"), 99)
        raise ValueError("stop")

    store.stage_file(snap.id, "manifest.toml", tmp_file(root, b""), 99)
    with pytest.raises(ValueError, match="stop"):
        store.commit(snap.id, blocking_check)
    assert entered.is_set() and os.listdir(root.tmp) == []
    assert store.get(snap.id).status == "PENDING"
    done = committed(store)
    with pytest.raises(storage.StatusConflict, match="only a PENDING"):
        store.commit(done.id, check)


def test_s8_deduplication_and_deletion(store, root):
    a, b = committed(store), committed(store)
    assert a.digests() == b.digests()
    blobs_before = sorted(d for _, d, _ in store.blobs.scan())
    assert len(blobs_before) == 2                        # manifest.toml and runs.jsonl
    store.delete(a.id)
    assert gc.collect(sh.engine(), root, store.blobs).files == 0
    assert sorted(d for _, d, _ in store.blobs.scan()) == blobs_before
    store.delete(b.id)
    freed = gc.collect(sh.engine(), root, store.blobs)
    assert (freed.files, freed.bytes) == (2, len(MANIFEST) + len(b'{"run": 1}\n'))
    assert list(store.blobs.scan()) == []
    with pytest.raises(storage.NotFound):
        store.get(a.id)


def test_deletion_rules(store, root):
    pending = store.create(origin="UPLOAD")
    stage(store, pending.id, {"x": b"1"})
    store.delete(pending.id)
    assert not os.path.exists(root.staging_dir(pending.id))
    pulled = store.create(origin="PULL")
    with pytest.raises(storage.StatusConflict, match="pull"):
        store.delete(pulled.id)
    used = committed(store)
    os.makedirs(os.path.join(root.builds_for(used.id), "k"))
    with pytest.raises(storage.SnapshotInUse, match="dataset ds_1"):
        store.delete(used.id, in_use=lambda id: "dataset ds_1")
    store.delete(used.id)
    assert not os.path.exists(root.builds_for(used.id))


# --- S9 to S11: the collector race, a crash in a commit, expiry --------------------------------

def test_s9_the_collector_waits_for_a_commit_between_moving_and_recording(root):
    paused, resume = threading.Event(), threading.Event()

    def checkpoint(name):
        if name == "blobs_moved":
            paused.set()
            assert resume.wait(30)

    blobs = LocalBlobStore(root)
    store = SnapshotStore(sh.engine(), root, blobs, checkpoint=checkpoint)
    first = SnapshotStore(sh.engine(), root, blobs)
    old = committed(first)
    first.delete(old.id)                   # its blobs are unreferenced but still on disk
    snap = store.create(origin="UPLOAD")
    stage(store, snap.id, {"manifest.toml": MANIFEST.encode(),
                           "data/runs.jsonl": b'{"run": 1}\n'})    # the same digests as `old`
    result: dict = {}
    committer = threading.Thread(target=lambda: result.update(c=store.commit(snap.id, check)))
    committer.start()
    assert paused.wait(30)                 # the commit found both blobs "already stored"
    collected: dict = {}
    collector = threading.Thread(target=lambda: collected.update(
        c=gc.collect(sh.engine(), root, blobs)))
    collector.start()
    collector.join(0.5)
    assert collector.is_alive()            # waits for the commit's blob lock
    resume.set()
    committer.join(30)
    collector.join(30)
    assert collected["c"].files == 0
    for _, entry in result["c"].snapshot.files.items():
        assert blobs.exists("default", entry["digest"])


def test_s10_a_crash_in_a_commit(store, root):
    snap = store.create(origin="UPLOAD")
    stage(store, snap.id, {"manifest.toml": MANIFEST.encode(), "data/runs.jsonl": b"crash\n"})
    with sh.engine().begin() as conn:
        db.cas(conn, db.snapshot, snap.id, "PENDING", "COMMITTING")
    moved = store.blobs.put_file("default", root.staged(snap.id, "data/runs.jsonl"), move=True)
    pull = store.create(origin="PULL")
    counts = store.recover({"code": "COMMIT_INTERRUPTED"}, {"code": "INTERRUPTED"})
    assert counts == {"commits": 1, "pull_snapshots": 1, "staging": 1}
    assert (store.get(snap.id).status, store.get(snap.id).error) == (
        "FAILED", {"code": "COMMIT_INTERRUPTED"})
    assert store.get(pull.id).error == {"code": "INTERRUPTED"}
    assert not os.path.exists(root.staging_dir(snap.id))
    assert gc.collect(sh.engine(), root, store.blobs).files == 1
    assert not store.blobs.exists("default", moved.digest)


def test_s11_expiry(store, root):
    snap = store.create(origin="UPLOAD", expires_at=db.utcnow())
    stage(store, snap.id, {"x": b"1"})
    later = store.create(origin="UPLOAD")
    assert store.expire({"code": "EXPIRED"}) == [snap.id]
    assert (store.get(snap.id).status, store.get(snap.id).error) == ("FAILED", {"code": "EXPIRED"})
    assert not os.path.exists(root.staging_dir(snap.id))
    assert store.get(later.id).status == "PENDING"


def test_unchanged_and_carried(store):
    parent = committed(store, origin="PULL")
    snap = store.create(origin="PULL", parent_id=parent.id)
    stage(store, snap.id, {"manifest.toml": MANIFEST.encode(),
                           "data/runs.jsonl": b'{"run": 1}\n'}, origin="PULL")
    same = store.commit(snap.id, check, unchanged_vs=parent.id)
    assert same.unchanged and same.snapshot.id == parent.id
    with pytest.raises(storage.NotFound):
        store.get(snap.id)
    snap = store.create(origin="PULL", parent_id=parent.id)
    stage(store, snap.id, {"manifest.toml": MANIFEST.encode(),
                           "data/runs.jsonl": b'{"run": 2}\n'}, origin="PULL")
    entry = {"digest": "0" * 32, "size": 3, "declared": False}
    done = store.commit(snap.id, check, carried={"pages/p/000001.json": entry},
                        connector_state={"k": 1}, unchanged_vs=parent.id)
    assert not done.unchanged
    assert done.snapshot.files["pages/p/000001.json"] == entry
    assert done.snapshot.connector_state == {"k": 1}


def test_verify_finds_missing_and_damaged_blobs(store, root):
    snap = committed(store)
    assert gc.verify(sh.engine(), root, digests=True) == []
    digest = snap.files["data/runs.jsonl"]["digest"]
    path = root.blob("default", digest)
    paths.make_writable(path)
    with open(path, "wb") as fh:
        fh.write(b'{"run": 9}\n')
    assert gc.verify(sh.engine(), root) == []
    assert [p.endswith("the bytes do not match the digest")
            for p in gc.verify(sh.engine(), root, digests=True)] == [True]
    store.blobs.delete("default", digest)
    assert [p.endswith(": missing") for p in gc.verify(sh.engine(), root)] == [True]


# --- Sources and pulls -------------------------------------------------------------------------

def test_sources_and_one_active_pull(store):
    sources, pulls = SourceStore(sh.engine()), PullStore(sh.engine())
    src = sources.create(name="s", connector="rest", config={"url": "u"}, acquisition_hash="h1",
                         secret=b"token", manifest_template="")
    assert src.has_secret and sources.list() == [src]
    with pytest.raises(storage.NameTaken):
        sources.create(name="s", connector="rest", config={}, acquisition_hash="h",
                       secret=None, manifest_template="")
    first = pulls.start(src.id, False, merges=lambda s: True)
    assert (first.status, first.parent_snapshot_id) == ("QUEUED", None)
    with pytest.raises(storage.PullActive):
        pulls.start(src.id, False, merges=lambda s: True)
    with pytest.raises(storage.PullActive):
        sources.update(src.id, lambda s: {"name": "t"})
    with pytest.raises(storage.PullActive):
        sources.delete(src.id)
    assert pulls.running(first.id) and not pulls.running(first.id)
    assert pulls.finish(first.id, "SUCCEEDED", stats={"records": 2})
    parent = committed(store, origin="PULL", source_id=src.id, acquisition_hash="h1")
    assert pulls.start(src.id, False, merges=lambda s: True).parent_snapshot_id == parent.id
    assert pulls.recover({"code": "INTERRUPTED"}) == 1
    sources.update(src.id, lambda s: {"acquisition_hash": "h2"})
    with pytest.raises(storage.LineageChanged):
        pulls.start(src.id, False, merges=lambda s: True)
    fresh = pulls.start(src.id, True, merges=lambda s: True)
    assert fresh.parent_snapshot_id is None and fresh.new_lineage
    pulls.finish(fresh.id, "FAILED", error={"code": "X"})
    other = pulls.start(src.id, False, merges=lambda s: False)    # not merging: no parent
    assert other.parent_snapshot_id is None
    pulls.finish(other.id, "FAILED")
    sources.delete(src.id)
    assert store.get(parent.id).source_id is None
    with sh.engine().connect() as conn:
        assert conn.execute(select(db.pull)).all() == []


def test_an_active_pull_protects_its_parent(store):
    sources, pulls = SourceStore(sh.engine()), PullStore(sh.engine())
    src = sources.create(name="s", connector="rest", config={}, acquisition_hash="h",
                         secret=None, manifest_template="")
    parent = committed(store, origin="PULL", source_id=src.id, acquisition_hash="h")
    pull = pulls.start(src.id, False, merges=lambda s: True)
    with pytest.raises(storage.SnapshotInUse, match=pull.id):
        store.delete(parent.id)
    pulls.finish(pull.id, "FAILED")
    store.delete(parent.id)


def test_storage_errors_pickle_with_their_fields():
    errors = [storage.BlobCorrupted("t", "d" * 32, 1, 2, "e" * 32), storage.BlobMissing("t", "d"),
              storage.TooLarge(5, "x"), storage.NotFound("snapshot", "s"),
              storage.SnapshotNotCommitted("s", "PENDING"), storage.SnapshotInUse("s", "x"),
              storage.PullActive("p"), storage.LineageChanged("p"), storage.NameTaken("n"),
              storage.RootLocked("/r"), storage.LayoutError("m"),
              storage.SnapshotInvalid(["a", "b"])]
    for err in errors:
        back = pickle.loads(pickle.dumps(err))
        assert type(back) is type(err) and str(back) == str(err)
        assert vars(back) == vars(err)
