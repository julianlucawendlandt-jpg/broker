"""`python -m service.tools` (docs/STORAGE.md): verify, gc and import-n8n-snapshot on a stopped
service's storage, with their exit codes (0 success, 1 problems found, 2 invalid input)."""
from __future__ import annotations

import json
import os

import pytest
from cryptography.fernet import Fernet

import data_inputs as di
import storage_helpers
from service import tools
from service_helpers import API, client, register, snapshot

PARITY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "n8n_parity")
TRAJECTORY = {"workflow_id": "W1", "result_node": "Result", "input_node": "Case Input",
              "case": "case_id", "run": ["run_id", "repeat"], "success": "success",
              "stage": ["failed_stage"], "version": "fingerprint", "trajectory": True,
              "outcome_nodes": ["Grade", "Result"],
              "exclude_fields": ["truth_total", "success", "failed_stage", "trap"]}


@pytest.fixture
def root(tmp_path):
    return tmp_path / "data_root"


def run(root, *args) -> int:
    return tools.main(["--data-root", str(root), "--database-url",
                       storage_helpers.database_url(), *args])


def blob_files(root) -> list[str]:
    return sorted(os.path.join(d, n) for d, _, names in os.walk(root / "blobs") for n in names)


def test_verify_finds_missing_and_damaged_blobs(root, tmp_path, capsys):
    tiny = di.tiny_ribo(str(tmp_path / "tiny"))
    with client(str(root)) as c:
        snapshot(c, os.path.dirname(tiny))
    assert run(root, "verify", "--digests") == 0
    first, second = blob_files(root)[:2]
    os.chmod(first, 0o644)
    with open(first, "r+b") as fh:                  # same size, other bytes
        byte = fh.read(1)
        fh.seek(0)
        fh.write(bytes([byte[0] ^ 1]))
    os.chmod(second, 0o644)
    os.remove(second)
    capsys.readouterr()
    assert run(root, "verify") == 1                 # sizes only: the missing blob
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 1 and out[0].endswith(": missing")
    assert run(root, "verify", "--digests") == 1
    assert len(capsys.readouterr().out.splitlines()) == 2


def test_gc_collects_what_no_snapshot_uses(root, tmp_path, capsys):
    tiny = di.tiny_ribo(str(tmp_path / "tiny"))
    with client(str(root)) as c:
        d = register(c, tiny).json()
        assert c.delete(f"{API}/datasets/{d['id']}").status_code == 204
        assert c.delete(f"{API}/snapshots/{d['snapshot']['id']}").status_code == 204
    assert blob_files(root)
    assert run(root, "gc") == 0
    assert "deleted 7 unreferenced file(s)" in capsys.readouterr().out
    assert blob_files(root) == []


def test_tools_need_a_stopped_service_and_a_database(root, capsys):
    with client(str(root)):
        assert run(root, "gc") == 2
    assert "another process uses this data root" in capsys.readouterr().err
    assert tools.main(["--data-root", str(root), "--database-url", "", "gc"]) == 2
    assert tools.main(["--data-root", str(root), "nonsense"]) == 2


def test_import_n8n_snapshot(root, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SECRETS_KEY", Fernet.generate_key().decode())
    with client(str(root)) as c:
        r = c.post(f"{API}/sources", json={
            "name": "agent", "connector": "n8n", "secret": "k",
            "config": {**TRAJECTORY, "base_url": "https://n8n.example.com"}})
        assert r.status_code == 201, r.text
        source = r.json()
    legacy = os.path.join(PARITY, "legacy_snapshot.json")
    assert run(root, "import-n8n-snapshot", "--source", "src_0000000000000000", legacy) == 2
    assert run(root, "import-n8n-snapshot", "--source", source["id"], legacy) == 0
    assert f"of source {source['id']}" in capsys.readouterr().out
    assert run(root, "import-n8n-snapshot", "--source", source["id"], legacy) == 2
    assert "has a committed snapshot already" in capsys.readouterr().err
    tampered = tmp_path / "tampered.json"
    with open(legacy, encoding="utf-8") as fh:
        body = json.load(fh)
    body["records"][0]["values"]["case_id"] = "other"
    tampered.write_text(json.dumps(body), encoding="utf-8")
    with client(str(root)) as c:
        (snap,) = c.get(f"{API}/snapshots", params={"source_id": source["id"]}).json()
        assert (snap["status"], snap["origin"], snap["pull_id"]) == ("COMMITTED", "PULL", None)
        with open(os.path.join(PARITY, "runs_trajectory.jsonl"), "rb") as fh:
            assert c.get(f"{API}/snapshots/{snap['id']}/files/runs.jsonl").content == fh.read()
        assert c.delete(f"{API}/snapshots/{snap['id']}").status_code == 204
    assert run(root, "import-n8n-snapshot", "--source", source["id"], str(tampered)) == 2
    assert "content hash" in capsys.readouterr().err
