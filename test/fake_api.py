"""A local HTTP server for connector and pull tests: routes by path prefix, records every
request. Reached over http://127.0.0.1, so clients need allow_insecure_http and
allow_private_hosts.

    with FakeApi() as api:
        api.route("/items", lambda req: (200, {}, b"[]"))
        api.url + "/items"
"""
from __future__ import annotations

import io
import json
import threading
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, BinaryIO


@dataclass(frozen=True)
class Request:
    path: str
    query: Mapping[str, str]
    headers: Mapping[str, str]          # lower-case names


Reply = tuple[int, Mapping[str, str], bytes]
Handler = Callable[[Request], Reply]


def json_reply(body: Any, status: int = 200, headers: Mapping[str, str] | None = None) -> Reply:
    return status, {"Content-Type": "application/json", **(headers or {})}, \
        json.dumps(body).encode("utf-8")


class FakeApi:
    def __init__(self) -> None:
        self.routes: dict[str, Handler] = {}
        self.requests: list[Request] = []
        api = self

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:           # noqa: N802 - http.server's name
                parts = urllib.parse.urlsplit(self.path)
                request = Request(path=parts.path,
                                  query=dict(urllib.parse.parse_qsl(parts.query)),
                                  headers={k.lower(): v for k, v in self.headers.items()})
                api.requests.append(request)
                prefix = max((p for p in api.routes if parts.path.startswith(p)), key=len,
                             default=None)
                status, headers, body = ((404, {}, b"no route") if prefix is None
                                         else api.routes[prefix](request))
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: Any) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def route(self, prefix: str, handler: Handler) -> None:
        self.routes[prefix] = handler

    def __enter__(self) -> FakeApi:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()


def n8n(api: FakeApi, executions: Sequence[Mapping[str, Any]], key: str,
        pending: Sequence[str] = (), page: int = 10) -> dict[str, Mapping[str, Any]]:
    """Serve n8n's executions API: summaries newest first, `page` per page with a cursor, and
    each execution with includeData; 401 without the key. Returns the store (change it to
    prune executions)."""
    store = {str(e["id"]): e for e in executions}

    def listing(req: Request) -> Reply:
        if req.headers.get("x-n8n-api-key") != key:
            return json_reply({"message": "unauthorized"}, 401)
        if req.path.rstrip("/") != "/api/v1/executions":
            return detail(req)
        summaries = [{"id": e["id"], "status": e["status"], "workflowId": req.query["workflowId"]}
                     for e in sorted(store.values(), key=lambda e: -int(e["id"]))]
        summaries += [{"id": p, "status": "running"} for p in pending]
        start = int(req.query.get("cursor", 0))
        size = min(page, int(req.query["limit"]))
        chunk = summaries[start:start + size]
        following = start + size if start + size < len(summaries) else None
        return json_reply({"data": chunk, "nextCursor": None if following is None
                           else str(following)})

    def detail(req: Request) -> Reply:
        eid = req.path.rsplit("/", 1)[-1]
        if eid not in store or req.query.get("includeData") != "true":
            return json_reply({"message": "not found"}, 404)
        return json_reply(store[eid])

    api.route("/api/v1/executions", listing)
    return store


class ParentFiles:
    """ParentFiles over a dict of bytes."""

    def __init__(self, files: Mapping[str, bytes]):
        self.files = dict(files)

    def relpaths(self) -> list[str]:
        return sorted(self.files)

    def open(self, relpath: str) -> BinaryIO:
        return io.BytesIO(self.files[relpath])
