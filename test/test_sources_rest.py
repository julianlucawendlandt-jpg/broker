"""The REST connector, the HTTP client and the helpers of `sources` (docs/STORAGE.md sections
9.4 to 9.6): JSON pointers, the config, pagination (P1), the page limit (P3), the egress rules
(P4), retries, byte limits and redaction. No network: a local server (fake_api) or an httpx
MockTransport with a fake resolver."""
from __future__ import annotations

import io
import json
import os
import socket

import httpx
import pytest

from fake_api import FakeApi, ParentFiles, json_reply
from sources import base, jsonptr, records
from sources.base import PullContext
from sources.errors import (EgressRefused, PullFormat, PullLimit, PullTimeout, PullTooLarge,
                            UpstreamError)
from sources.http import Auth, Budget, HttpClient

SECRET = "s3cr3t-value"


def client(**kwargs) -> HttpClient:
    options = {"timeout": 10, "max_response_bytes": 1 << 20, "budget": Budget(1 << 24),
               "allow_private_hosts": True, "allow_insecure_http": True, "sleep": lambda s: None}
    return HttpClient(**{**options, **kwargs})


def pull(config, out_dir, secret=None, parent=None, http=None):
    os.makedirs(out_dir, exist_ok=True)
    http = http or client()
    with http:
        ctx = PullContext(pull_id="pull_00000000000000aa", config=config, secret=secret,
                          http=http, out_dir=out_dir, parent=parent, state={},
                          progress=lambda message, counts: None, deadline_passed=lambda: False)
        result = base.get("rest").pull(ctx)
    found = {}
    for dirpath, _, names in os.walk(out_dir):
        for name in names:
            path = os.path.join(dirpath, name)
            with open(path, "rb") as fh:
                found[os.path.relpath(path, out_dir).replace(os.sep, "/")] = fh.read()
    return result, found


def lines(data: bytes) -> list:
    return [json.loads(line) for line in data.splitlines()]


# --- JSON pointers and records -----------------------------------------------------------------

def test_json_pointers():
    doc = {"a": [{"b/c": 1, "m~n": 2}], "": 3}
    assert jsonptr.resolve(doc, "") is doc
    assert jsonptr.resolve(doc, "/a/0/b~1c") == 1
    assert jsonptr.resolve(doc, "/a/0/m~0n") == 2
    assert jsonptr.resolve(doc, "/") == 3
    assert jsonptr.resolve(doc, "/a/01", None) is None          # no leading zeros
    assert jsonptr.resolve(doc, "/a/1", "x") == "x"
    with pytest.raises(KeyError):
        jsonptr.resolve(doc, "/zz")
    assert jsonptr.problems("a", "w") == [
        "w: 'a' is not a JSON pointer: it is empty or starts with '/'"]
    assert jsonptr.problems("/a~2", "w")[0].endswith("'~' is followed by 0 or 1")
    assert jsonptr.problems(3, "w") == ["w: 3 is not a JSON pointer (a string)"]


def test_canonical_json_and_keyed_merge():
    assert records.canonical_json({"b": 1, "a": "é"}) == '{"a":"é","b":1}'
    parent = io.BytesIO(b'{"id": 1, "v": "old"}\n{"id":"1","v":"str"}\n')
    out = io.BytesIO()
    counts = records.merge_keyed(parent, [{"id": 1, "v": "new"}, {"id": 2}, {"id": 2, "v": 9}],
                                 "/id", out)
    assert counts == {"kept": 2, "added": 1, "duplicates": 2}
    assert out.getvalue() == b'{"id": 1, "v": "old"}\n{"id":"1","v":"str"}\n{"id":2}\n'
    for bad in ({"id": True}, {"id": 1.5}, {}):
        with pytest.raises(ValueError, match="no string or integer key"):
            records.merge_keyed(None, [bad], "/id", io.BytesIO())


# --- Config ------------------------------------------------------------------------------------

def test_rest_config_problems():
    rest = base.get("rest")
    assert rest.check_config({"url": "ftp://x", "format": "json", "json": {"records": "x",
                                                                         "mode": "append"},
                              "auth": {"kind": "header"},
                              "headers": {"Cookie": "c"}, "extra": 1}) == [
        "unknown keys: ['extra']", "url: an http or https URL is required",
        "auth.name: the header name is required for auth.kind header",
        "headers: 'Cookie' is not allowed (secrets go through auth)",
        "json.records: 'x' is not a JSON pointer: it is empty or starts with '/'",
        "json.key: a JSON pointer is required for mode append"]
    assert rest.check_config({"url": "https://u:p@h/x", "format": "file",
                              "file": {"output": "../x"}}) == [
        "url: credentials belong in auth, not in the URL",
        "file.output: '../x' is not a relative path with '/' separators"]
    assert rest.check_config({"url": "https://h/x", "format": "json",
                              "auth": {"kind": "header", "name": "X-Key"},
                              "headers": {"x-key": "v"},
                              "json": {"records": "", "pagination": {"kind": "page",
                                                                     "size_param": "n"}}}) == [
        "headers: 'x-key' is not allowed (secrets go through auth)",
        "json.pagination.param: the query parameter is required",
        "json.pagination.start: an integer is required",
        "json.pagination.size: required with size_param"]
    good = {"url": "https://h/x", "format": "json", "auth": {"kind": "bearer"},
            "json": {"records": "/data", "mode": "append", "key": "/id"}}
    assert rest.check_config(good) == []
    assert rest.needs_secret(good) and rest.merges(good) and rest.outputs(good) == (
        "records.jsonl",)
    assert rest.acquisition_fields(good) == good
    assert rest.default_template(good, "n") is None


# --- P1: pagination ----------------------------------------------------------------------------

ITEMS = [{"id": i, "name": f"n{i}"} for i in range(7)]


def test_p1_cursor_pagination(tmp_path):
    with FakeApi() as api:
        def page(req):
            start = int(req.query.get("cursor", 0))
            following = start + 3 if start + 3 < len(ITEMS) else None
            return json_reply({"data": ITEMS[start:start + 3], "next_cursor": following})
        api.route("/items", page)
        config = {"url": api.url + "/items", "query": {"status": "done"}, "format": "json",
                  "json": {"records": "/data", "pagination": {
                      "kind": "cursor", "cursor": "/next_cursor", "param": "cursor"}}}
        assert base.get("rest").check_config(config) == []
        result, files = pull(config, str(tmp_path / "out"))
    assert files["records.jsonl"] == b"".join(records.jsonl_line(i) for i in ITEMS)
    assert result.stats == {"pages": 3, "records": 7}
    assert sorted(files) == ["pages/pull_00000000000000aa/000001.json",
                             "pages/pull_00000000000000aa/000002.json",
                             "pages/pull_00000000000000aa/000003.json", "records.jsonl"]
    assert [r.query for r in api.requests] == [
        {"status": "done"}, {"status": "done", "cursor": "3"}, {"status": "done", "cursor": "6"}]


def test_p1_page_pagination(tmp_path):
    def page(req):
        n, size = int(req.query["p"]), int(req.query["per"])
        return json_reply({"data": ITEMS[(n - 1) * size:n * size]})

    with FakeApi() as api:
        api.route("/items", page)
        config = {"url": api.url + "/items", "format": "json",
                  "json": {"records": "/data", "keep_pages": False,
                           "pagination": {"kind": "page", "param": "p", "start": 1,
                                          "size_param": "per", "size": 3}}}
        result, files = pull(config, str(tmp_path / "out"))
    assert lines(files["records.jsonl"]) == ITEMS
    assert sorted(files) == ["records.jsonl"]           # keep_pages false
    assert [r.query["p"] for r in api.requests] == ["1", "2", "3"]   # stops at a short page
    assert result.stats == {"pages": 3, "records": 7}


def test_records_pointer_empty_is_one_record_per_page(tmp_path):
    with FakeApi() as api:
        api.route("/one", lambda req: json_reply({"id": 1}))
        config = {"url": api.url + "/one", "format": "json", "json": {"records": ""}}
        _, files = pull(config, str(tmp_path / "out"))
    assert lines(files["records.jsonl"]) == [{"id": 1}]


def test_p1_link_pagination(tmp_path):
    with FakeApi() as api:
        def page(req):
            n = int(req.query.get("page", 1))
            link = {"Link": f'</items?page={n + 1}>; rel="next"'} if n < 3 else {}
            return json_reply({"items": ITEMS[(n - 1) * 3:n * 3]}, headers=link)
        api.route("/items", page)
        config = {"url": api.url + "/items", "format": "json",
                  "json": {"records": "/items", "pagination": {"kind": "link"}}}
        result, files = pull(config, str(tmp_path / "out"))
    assert lines(files["records.jsonl"]) == ITEMS
    assert result.stats["pages"] == 3


def test_append_mode_merges_by_key_and_carries_pages(tmp_path):
    with FakeApi() as api:
        api.route("/items", lambda req: json_reply({"data": [{"id": 2, "v": "new"}, {"id": 9}]}))
        config = {"url": api.url + "/items", "format": "json",
                  "json": {"records": "/data", "mode": "append", "key": "/id"}}
        parent = ParentFiles({"records.jsonl": b'{"id":2,"v":"old"}\n',
                              "pages/pull_1/000001.json": b"{}", "manifest.toml": b""})
        result, files = pull(config, str(tmp_path / "out"), parent=parent)
    assert files["records.jsonl"] == b'{"id":2,"v":"old"}\n{"id":9}\n'
    assert result.carried == ("pages/pull_1/000001.json",)
    assert result.stats == {"pages": 1, "records": 2, "new": 1, "total": 2}


def test_file_format_and_auth_kinds(tmp_path):
    with FakeApi() as api:
        api.route("/f.csv", lambda req: (200, {}, b"a,b\n1,2\n"))
        config = {"url": api.url + "/f.csv", "format": "file", "auth": {"kind": "query",
                                                                         "name": "key"},
                  "file": {"output": "data/f.csv"}}
        result, files = pull(config, str(tmp_path / "out"), secret=SECRET)
        assert files == {"data/f.csv": b"a,b\n1,2\n"} and result.stats == {"bytes": 8}
        assert api.requests[-1].query == {"key": SECRET}
        pull({**config, "auth": {"kind": "bearer"}}, str(tmp_path / "b"), secret=SECRET)
        assert api.requests[-1].headers["authorization"] == f"Bearer {SECRET}"
        pull({**config, "auth": {"kind": "header", "name": "X-Key"}}, str(tmp_path / "h"),
             secret=SECRET)
        assert api.requests[-1].headers["x-key"] == SECRET


# --- P3 and formats ----------------------------------------------------------------------------

def test_p3_the_page_limit_fails_the_pull(tmp_path):
    with FakeApi() as api:
        api.route("/items", lambda req: json_reply({"data": [1], "next": "more"}))
        config = {"url": api.url + "/items", "format": "json",
                  "json": {"records": "/data", "max_pages": 4, "pagination": {
                      "kind": "cursor", "cursor": "/next", "param": "c"}}}
        with pytest.raises(PullLimit, match="max_pages = 4"):
            pull(config, str(tmp_path / "out"))
        assert len(api.requests) == 4


def test_records_that_are_not_an_array_name_the_page(tmp_path):
    with FakeApi() as api:
        api.route("/items", lambda req: json_reply({"data": {"x": 1}}))
        config = {"url": api.url + "/items", "format": "json", "json": {"records": "/data"}}
        with pytest.raises(PullFormat, match=r"page 1 .*not an array \(found dict\)"):
            pull(config, str(tmp_path / "out"))
        api.route("/items", lambda req: (200, {}, b"<html>"))
        with pytest.raises(PullFormat, match="not JSON"):
            pull(config, str(tmp_path / "out2"))


# --- P4: egress --------------------------------------------------------------------------------

def resolver(table):
    def resolve(host, port, type=0):
        if host not in table:
            raise socket.gaierror("unknown host")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (table[host], port))]
    return resolve


HOSTS = {"api.example.com": "93.184.216.34", "cdn.example.net": "151.101.1.1",
         "internal.example.com": "10.0.0.5", "meta.example.com": "169.254.169.254",
         "mapped.example.com": "::ffff:127.0.0.1"}


def mocked(handler, **kwargs) -> HttpClient:
    options = {"timeout": 5, "max_response_bytes": 1 << 20, "budget": Budget(1 << 20),
               "resolve": resolver(HOSTS), "transport": httpx.MockTransport(handler),
               "sleep": lambda s: None}
    return HttpClient(**{**options, **kwargs})


def test_p4_egress_rules():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={})

    http = mocked(handler)
    with pytest.raises(EgressRefused, match="only https"):
        http.get("http://api.example.com/x")
    for host in ("internal.example.com", "meta.example.com", "mapped.example.com"):
        with pytest.raises(EgressRefused, match="not a public address"):
            http.get(f"https://{host}/x")
    with FakeApi() as api, pytest.raises(EgressRefused, match="not a public address"):
        HttpClient(timeout=5, max_response_bytes=1, budget=Budget(1),
                   allow_insecure_http=True).get(api.url)
    assert seen == []
    assert http.get("https://api.example.com/x").status == 200


def test_p4_redirects_are_checked_and_drop_the_secret_across_hosts():
    seen = []

    def handler(request):
        seen.append(request)
        if request.url.host == "api.example.com" and request.url.path == "/start":
            return httpx.Response(302, headers={"Location": "https://cdn.example.net/file"})
        if request.url.path == "/inner":
            return httpx.Response(302, headers={"Location": "https://internal.example.com/x"})
        if request.url.path == "/loop":
            return httpx.Response(302, headers={"Location": "/loop"})
        return httpx.Response(200, content=b"ok")

    http = mocked(handler)
    http.authorize(Auth.for_url("header", "X-Key", SECRET, "https://api.example.com"))
    assert http.get("https://api.example.com/start").content == b"ok"
    assert seen[0].headers["x-key"] == SECRET
    assert "x-key" not in seen[1].headers and seen[1].url.host == "cdn.example.net"
    with pytest.raises(EgressRefused):
        http.get("https://api.example.com/inner")
    with pytest.raises(UpstreamError, match="more than 5 redirects"):
        http.get("https://api.example.com/loop")
    seen.clear()
    http.authorize(Auth.for_url("query", "key", SECRET, "https://api.example.com"))

    def echo(request):
        seen.append(request)
        if request.url.host == "api.example.com":
            return httpx.Response(302, headers={
                "Location": f"https://cdn.example.net/f?key={SECRET}&a=1"})
        return httpx.Response(200, content=b"ok")

    http = mocked(echo)
    http.authorize(Auth.for_url("query", "key", SECRET, "https://api.example.com"))
    http.get("https://api.example.com/start")
    assert seen[0].url.params["key"] == SECRET
    assert "key" not in seen[1].url.params and seen[1].url.params["a"] == "1"


# --- Retries, limits, time, redaction ----------------------------------------------------------

def test_retries_and_retry_after():
    waits, statuses = [], [503, 429, 200]

    def handler(request):
        status = statuses.pop(0)
        headers = {"Retry-After": "120"} if status == 429 else {}
        return httpx.Response(status, headers=headers, content=b"{}")

    http = mocked(handler, sleep=waits.append)
    assert http.get("https://api.example.com/x").status == 200
    assert waits == [1.0, 60.0]                   # Retry-After capped at 60 s
    calls = []

    def failing(request):
        calls.append(1)
        return httpx.Response(500)

    with pytest.raises(UpstreamError, match="HTTP 500"):
        mocked(failing).get("https://api.example.com/x")
    assert len(calls) == 4                        # one try and 3 retries
    calls.clear()

    def missing(request):
        calls.append(1)
        return httpx.Response(404)

    with pytest.raises(UpstreamError, match="HTTP 404 Not Found"):
        mocked(missing).get("https://api.example.com/x")
    assert len(calls) == 1

    def broken(request):
        raise httpx.ConnectError("refused")

    waits.clear()
    with pytest.raises(UpstreamError, match="ConnectError"):
        mocked(broken, sleep=waits.append).get("https://api.example.com/x")
    assert waits == [1.0, 2.0, 4.0]


def test_byte_limits_and_the_deadline():
    def big(request):
        return httpx.Response(200, content=b"x" * 2000)

    with pytest.raises(PullTooLarge, match="exceeds 1000 bytes|has 2000 bytes"):
        HttpClient(timeout=5, max_response_bytes=1000, budget=Budget(1 << 20),
                   resolve=resolver(HOSTS), transport=httpx.MockTransport(big)).get(
            "https://api.example.com/x")
    budget = Budget(3000)
    http = HttpClient(timeout=5, max_response_bytes=5000, budget=budget, resolve=resolver(HOSTS),
                      transport=httpx.MockTransport(big))
    http.get("https://api.example.com/x")
    with pytest.raises(PullTooLarge, match="more than 3000 bytes"):
        http.get("https://api.example.com/x")
    late = mocked(big, deadline_passed=lambda: True)
    with pytest.raises(PullTimeout):
        late.get("https://api.example.com/x")


def test_errors_never_show_the_secret():
    def handler(request):
        return httpx.Response(403)

    http = mocked(handler)
    http.authorize(Auth.for_url("query", "token", SECRET, "https://api.example.com"))
    with pytest.raises(UpstreamError) as err:
        http.get("https://api.example.com/x", params={"a": "1"})
    assert SECRET not in str(err.value)
    assert str(err.value) == "GET https://api.example.com/x?a=1: HTTP 403 Forbidden"
    assert SECRET not in repr(Auth.for_url("header", "k", SECRET, "https://h"))
