"""Sources and pulls through the service (docs/STORAGE.md, section 9): the source checks, pulls
of the REST and n8n connectors against a local server, and the acceptance tests P2 and P5 to
P8. No network: every API is a fake_api server on 127.0.0.1."""
from __future__ import annotations

import json
import logging
import os
import threading

import pytest
from cryptography.fernet import Fernet

import storage_helpers
from fake_api import FakeApi, json_reply, n8n
from service_helpers import API, client, parse_sse, problem
from storage.blobs import LocalBlobStore
from storage.paths import DataRoot
from storage.pulls import PullStore
from storage.snapshots import SnapshotStore

WAIT = 30.0
SECRET = "s3cr3t-value-never-shown"
TEMPLATE = """\
[dataset]
id = "items"
adapter = "workflow_runs"

[[replicates]]
id = "runs"
kind = "INDEPENDENT"
files = [{ path = "records.jsonl" }]
"""
PARITY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "n8n_parity")


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv("SECRETS_KEY", Fernet.generate_key().decode())


@pytest.fixture
def root(tmp_path):
    return tmp_path / "data_root"


@pytest.fixture
def api(root, key):
    with client(str(root), allow_private_hosts=True, allow_insecure_http=True) as c:
        yield c


def rest_config(url: str, **json_options) -> dict:
    return {"url": url, "format": "json",
            "json": {"records": "/data", "mode": "append", "key": "/id", **json_options}}


def create(c, name="items", **body):
    return c.post(f"{API}/sources", json={"name": name, **body})


def pulled(c, source_id: str, **body) -> dict:
    """Start a pull and wait for its end (its event stream closes); the finished pull."""
    r = c.post(f"{API}/sources/{source_id}/pulls", json=body)
    assert r.status_code == 202, r.text
    pull = r.json()
    events = parse_sse(c.get(f"{API}/pulls/{pull['id']}/events").text)
    assert json.loads(events[-1][2])["status"] in ("SUCCEEDED", "FAILED")
    return c.get(f"{API}/pulls/{pull['id']}").json()


def items_api(api: FakeApi, items: list[dict]) -> None:
    api.route("/items", lambda req: json_reply({"data": list(items)}))


# --- Sources -----------------------------------------------------------------------------------

def test_a_source_is_checked_before_it_is_stored(api):
    body = problem(create(api, connector="ftp", config={}), 422, "REQUEST_INVALID")
    assert body["problems"] == ["connector: no connector 'ftp'; connectors: n8n, rest"]
    body = problem(create(api, connector="rest", config={"url": "https://h/x"}), 422,
                   "REQUEST_INVALID")
    assert body["problems"] == ["config: format: json or file"]
    good = rest_config("https://api.example.com/items")
    body = problem(create(api, connector="rest", config=good), 422, "REQUEST_INVALID")
    assert body["problems"] == ["manifest_template: required, the rest connector has no default "
                                "for this config"]
    wrong = TEMPLATE.replace("workflow_runs", "rna").replace("records.jsonl", "other.jsonl")
    body = problem(create(api, connector="rest", config=good, manifest_template=wrong), 422,
                   "REQUEST_INVALID")
    assert body["problems"] == [
        "manifest_template: [dataset] adapter 'rna' is not one of mpra_polysome, ribo, "
        "workflow_runs",
        "manifest_template: names 'other.jsonl', which the connector does not write (it writes "
        "records.jsonl)"]
    bearer = {**good, "auth": {"kind": "bearer"}}
    body = problem(create(api, connector="rest", config=bearer, manifest_template=TEMPLATE), 422,
                   "REQUEST_INVALID")
    assert body["problems"] == ["secret: the rest connector needs a secret for this config"]
    assert api.get(f"{API}/sources").json() == []


def test_sources_are_created_changed_and_deleted(api):
    config = rest_config("https://api.example.com/items")
    r = create(api, connector="rest", config=config, manifest_template=TEMPLATE)
    assert r.status_code == 201, r.text
    source = r.json()
    assert (source["name"], source["has_secret"], source["config"]) == ("items", False, config)
    assert set(source) == {"id", "name", "connector", "config", "has_secret",
                           "manifest_template", "acquisition_hash", "created_at", "updated_at"}
    problem(create(api, connector="rest", config=config, manifest_template=TEMPLATE), 409,
            "CONFLICT")
    changed = api.patch(f"{API}/sources/{source['id']}",
                        json={"config": {**config, "query": {"a": 1}}}).json()
    assert changed["acquisition_hash"] != source["acquisition_hash"]
    assert changed["manifest_template"] == TEMPLATE
    renamed = api.patch(f"{API}/sources/{source['id']}", json={"name": "renamed"}).json()
    assert renamed["acquisition_hash"] == changed["acquisition_hash"]
    assert [s["name"] for s in api.get(f"{API}/sources").json()] == ["renamed"]
    assert api.delete(f"{API}/sources/{source['id']}").status_code == 204
    problem(api.get(f"{API}/sources/{source['id']}"), 404, "NOT_FOUND")
    problem(api.get(f"{API}/sources/{source['id']}/pulls"), 404, "NOT_FOUND")


# --- Pulls -------------------------------------------------------------------------------------

def test_p2_append_deduplicates_and_nothing_new_is_unchanged(api):
    """With keep_pages (the default) every pull also keeps its raw pages, so only a source
    without them can find a pull unchanged."""
    items = [{"id": 1, "v": "a"}, {"id": 2, "v": "b"}]
    with FakeApi() as server:
        items_api(server, items)
        config = rest_config(server.url + "/items", keep_pages=False)
        source = create(api, connector="rest", config=config, manifest_template=TEMPLATE).json()
        first = pulled(api, source["id"])
        assert (first["status"], first["unchanged"], first["parent_snapshot_id"]) == (
            "SUCCEEDED", False, None)
        items.append({"id": 3, "v": "c"})
        items[0]["v"] = "changed"           # a record keeps its first version
        second = pulled(api, source["id"])
        assert second["parent_snapshot_id"] == first["snapshot_id"]
        assert second["stats"] == {"pages": 1, "records": 3, "new": 1, "total": 3}
        third = pulled(api, source["id"])
    assert (third["status"], third["unchanged"], third["snapshot_id"]) == (
        "SUCCEEDED", True, second["snapshot_id"])
    snapshots = api.get(f"{API}/snapshots", params={"source_id": source["id"]}).json()
    assert [s["id"] for s in snapshots] == [second["snapshot_id"], first["snapshot_id"]]
    snap = snapshots[0]
    assert (snap["origin"], snap["pull_id"], snap["parent_id"], snap["source"]) == (
        "PULL", second["id"], first["snapshot_id"], {"id": source["id"], "name": "items"})
    records = api.get(f"{API}/snapshots/{snap['id']}/files/records.jsonl").content
    assert records == b'{"id":1,"v":"a"}\n{"id":2,"v":"b"}\n{"id":3,"v":"c"}\n'
    manifest = api.get(f"{API}/snapshots/{snap['id']}/files/manifest.toml").content
    assert manifest.decode("utf-8") == TEMPLATE
    pulls = api.get(f"{API}/sources/{source['id']}/pulls").json()
    assert [p["id"] for p in pulls] == [third["id"], second["id"], first["id"]]


def test_p3_a_failed_pull_leaves_no_snapshot(api, root):
    with FakeApi() as server:
        server.route("/items", lambda req: json_reply(
            {"data": [{"id": int(req.query.get("page", 0))}]}))
        config = {**rest_config(server.url + "/items", max_pages=2,
                                pagination={"kind": "page", "param": "page", "start": 0})}
        source = create(api, connector="rest", config=config, manifest_template=TEMPLATE).json()
        pull = pulled(api, source["id"])
    assert (pull["status"], pull["error"]["code"], pull["snapshot_id"]) == (
        "FAILED", "PULL_LIMIT", None)
    failed = api.get(f"{API}/snapshots", params={"source_id": source["id"]}).json()
    assert [(s["status"], s["error"]["code"]) for s in failed] == [("FAILED", "PULL_LIMIT")]
    assert os.listdir(root / "staging") == [] and os.listdir(root / "tmp") == []
    events = parse_sse(api.get(f"{API}/pulls/{pull['id']}/events").text)
    assert [e[1] for e in events][-2:] == ["pull.error", "pull.status"]
    assert json.loads(events[-2][2])["code"] == "PULL_LIMIT"


def test_p5_secrets_never_leave_the_service(api, caplog):
    caplog.set_level(logging.DEBUG)
    seen = []

    def protected(req):
        seen.append(req.headers.get("authorization"))
        if req.headers.get("authorization") != f"Bearer {SECRET}":
            return json_reply({"message": "no"}, 401)
        return json_reply({"data": [{"id": 1}]})

    texts = []
    with FakeApi() as server:
        server.route("/items", protected)
        config = {**rest_config(server.url + "/items"), "auth": {"kind": "bearer"}}
        r = create(api, connector="rest", config=config, manifest_template=TEMPLATE,
                   secret=SECRET)
        assert r.status_code == 201, r.text
        source = r.json()
        assert source["has_secret"] is True
        texts.append(r.text)
        good = pulled(api, source["id"])
        assert good["status"] == "SUCCEEDED", good
        r = api.patch(f"{API}/sources/{source['id']}", json={"secret": "wrong-" + SECRET})
        texts.append(r.text)
        bad = pulled(api, source["id"])
        query = {**rest_config(server.url + "/items"),
                 "auth": {"kind": "query", "name": "api_key"}}
        r = api.patch(f"{API}/sources/{source['id']}",
                      json={"config": query, "secret": SECRET})
        texts.append(r.text)
        by_query = pulled(api, source["id"], new_lineage=True)
    assert seen[0] == f"Bearer {SECRET}"
    assert (bad["status"], bad["error"]["code"]) == ("FAILED", "UPSTREAM_ERROR")
    assert (by_query["status"], by_query["error"]["code"]) == ("FAILED", "UPSTREAM_ERROR")
    for path in ("/sources", f"/sources/{source['id']}", f"/sources/{source['id']}/pulls",
                 f"/pulls/{bad['id']}", f"/pulls/{bad['id']}/events",
                 f"/pulls/{by_query['id']}/events"):
        texts.append(api.get(f"{API}{path}").text)
    texts.append(caplog.text)
    for text in texts:
        assert SECRET not in text
    removed = api.patch(f"{API}/sources/{source['id']}",
                        json={"secret": None, "config": rest_config(server.url + "/items")})
    assert removed.json()["has_secret"] is False


def test_p5_without_a_key_secrets_are_unavailable(root, monkeypatch):
    monkeypatch.delenv("SECRETS_KEY", raising=False)
    with client(str(root)) as c:
        config = {**rest_config("https://api.example.com/items"), "auth": {"kind": "bearer"}}
        problem(create(c, connector="rest", config=config, manifest_template=TEMPLATE,
                       secret=SECRET), 503, "SECRETS_UNAVAILABLE")
        assert c.get(f"{API}/sources").json() == []


def test_a_malformed_key_refuses_to_start(root, monkeypatch):
    monkeypatch.setenv("SECRETS_KEY", "not-a-key")
    with pytest.raises(ValueError, match="SECRETS_KEY is not a Fernet key"), client(str(root)):
        pass


def test_p6_one_pull_at_a_time(api):
    entered, release = threading.Event(), threading.Event()

    def slow(req):
        entered.set()
        release.wait(WAIT)
        return json_reply({"data": [{"id": 1}]})

    with FakeApi() as server:
        server.route("/items", slow)
        source = create(api, connector="rest", config=rest_config(server.url + "/items"),
                        manifest_template=TEMPLATE).json()
        barrier, answers = threading.Barrier(2), []

        def start():
            barrier.wait(WAIT)
            answers.append(api.post(f"{API}/sources/{source['id']}/pulls", json={}))

        threads = [threading.Thread(target=start) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(WAIT)
        try:
            assert sorted(r.status_code for r in answers) == [202, 409]
            (refused,) = [r for r in answers if r.status_code == 409]
            problem(refused, 409, "PULL_ACTIVE")
            assert entered.wait(WAIT)
            problem(api.patch(f"{API}/sources/{source['id']}", json={"name": "x"}), 409,
                    "PULL_ACTIVE")
            problem(api.delete(f"{API}/sources/{source['id']}"), 409, "PULL_ACTIVE")
        finally:
            release.set()
        (started,) = [r.json() for r in answers if r.status_code == 202]
        parse_sse(api.get(f"{API}/pulls/{started['id']}/events").text)
    assert api.get(f"{API}/pulls/{started['id']}").json()["status"] == "SUCCEEDED"


def test_p7_lineage(api):
    with FakeApi() as server:
        items_api(server, [{"id": 1}])
        config = rest_config(server.url + "/items")
        source = create(api, connector="rest", config=config, manifest_template=TEMPLATE).json()
        first = pulled(api, source["id"])
        api.patch(f"{API}/sources/{source['id']}", json={"config": {**config, "query": {"q": 1}}})
        body = problem(api.post(f"{API}/sources/{source['id']}/pulls", json={}), 409,
                       "LINEAGE_CHANGED")
        assert "new_lineage" in body["detail"]
        fresh = pulled(api, source["id"], new_lineage=True)
    assert (fresh["status"], fresh["new_lineage"], fresh["parent_snapshot_id"]) == (
        "SUCCEEDED", True, None)
    assert fresh["snapshot_id"] != first["snapshot_id"]


def test_p7_n8n_success_rule_changes_keep_the_lineage(api):
    with open(os.path.join(PARITY, "executions.json"), encoding="utf-8") as fh:
        executions = json.load(fh)
    with FakeApi() as server:
        n8n(server, executions, SECRET)
        config = {"base_url": server.url, "workflow_id": "W1", "result_node": "Result",
                  "input_node": "Case Input", "case": "case_id", "run": ["run_id", "repeat"],
                  "success": {"field": "outcome", "equals": "ok"},
                  "stage": ["failed_stage", "outcome"], "version": {"field": "agent_version"},
                  "attributes": ["doc_type", "pages"]}
        r = create(api, name="agent", connector="n8n", config=config, secret=SECRET)
        assert r.status_code == 201, r.text
        source = r.json()
        assert 'adapter = "workflow_runs"' in source["manifest_template"]
        first = pulled(api, source["id"])
        assert first["status"] == "SUCCEEDED", first
        api.patch(f"{API}/sources/{source['id']}",
                  json={"config": {**config, "success": {"field": "outcome", "equals": "done"}}})
        second = pulled(api, source["id"])
        api.patch(f"{API}/sources/{source['id']}", json={"config": {**config, "workflow_id": "W2"}})
        problem(api.post(f"{API}/sources/{source['id']}/pulls", json={}), 409, "LINEAGE_CHANGED")
    assert (second["status"], second["parent_snapshot_id"]) == ("SUCCEEDED", first["snapshot_id"])
    files = api.get(f"{API}/snapshots/{second['snapshot_id']}/files").json()
    assert {f["relpath"] for f in files} == {"executions.jsonl", "runs.jsonl", "manifest.toml"}
    registered = api.post(f"{API}/datasets", json={"snapshot_id": second["snapshot_id"]})
    assert registered.status_code == 201, registered.text
    assert registered.json()["snapshot"]["origin"] == "PULL"


def test_p8_a_pull_interrupted_by_a_stop_fails_at_start(root, key):
    with client(str(root)) as c:
        source = create(c, connector="rest", config=rest_config("https://api.example.com/x"),
                        manifest_template=TEMPLATE).json()
    engine = storage_helpers.engine()
    pulls = PullStore(engine)
    pull = pulls.start(source["id"], False, merges=lambda s: True)
    assert pulls.running(pull.id)
    data_root = DataRoot(str(root))
    snap = SnapshotStore(engine, data_root, LocalBlobStore(data_root)).create(
        origin="PULL", source_id=source["id"], pull_id=pull.id)
    with client(str(root)) as c:
        found = c.get(f"{API}/pulls/{pull.id}").json()
        assert (found["status"], found["error"]["code"]) == ("FAILED", "INTERRUPTED")
        events = parse_sse(c.get(f"{API}/pulls/{pull.id}/events").text)
        assert [(e[1], json.loads(e[2])) for e in events] == [
            ("pull.status", {"status": "FAILED"})]
        failed = c.get(f"{API}/snapshots/{snap.id}").json()
        assert (failed["status"], failed["error"]["code"]) == ("FAILED", "INTERRUPTED")


def test_deleting_a_source_keeps_its_snapshots(api):
    with FakeApi() as server:
        items_api(server, [{"id": 1}])
        source = create(api, connector="rest", config=rest_config(server.url + "/items"),
                        manifest_template=TEMPLATE).json()
        pull = pulled(api, source["id"])
    assert api.delete(f"{API}/sources/{source['id']}").status_code == 204
    snap = api.get(f"{API}/snapshots/{pull['snapshot_id']}").json()
    assert (snap["status"], snap["source"]) == ("COMMITTED", None)
    problem(api.get(f"{API}/pulls/{pull['id']}"), 404, "NOT_FOUND")


def test_the_janitor_prunes_superseded_pull_snapshots(root, key):
    items = []
    with client(str(root), allow_private_hosts=True, allow_insecure_http=True,
                keep_pull_snapshots=2) as c, FakeApi() as server:
        items_api(server, items)
        source = create(c, connector="rest", config=rest_config(server.url + "/items"),
                        manifest_template=TEMPLATE).json()
        made = []
        for i in range(4):
            items.append({"id": i})
            made.append(pulled(c, source["id"])["snapshot_id"])
        c.app.state.runtime.janitor.run_once()
        kept = [s["id"] for s in c.get(f"{API}/snapshots", params={"source_id": source["id"]})
                .json()]
    assert kept == [made[3], made[2]]
