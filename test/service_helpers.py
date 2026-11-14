"""Test helpers of the service: clients, waiting for runs, reading event streams, and job targets
that worker processes can import."""
from __future__ import annotations

import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi.testclient import TestClient

from service.app import create_app
from service.config import ServiceConfig

API = "/api/v1"
TERMINAL = ("SUCCEEDED", "FAILED", "CANCELLED")


@contextmanager
def client(workspace: str, job_target: Any = None, **config: Any) -> Iterator[TestClient]:
    """A TestClient (lifespan running) on a service with the inline executor by default."""
    config.setdefault("executor", "inline")
    app = create_app(ServiceConfig(workspace=workspace, **config), job_target=job_target)
    with TestClient(app) as c:
        yield c


def wait(c: TestClient, run_id: str, until: tuple[str, ...] = TERMINAL,
         timeout: float = 300.0) -> dict:
    """The run once its status is in `until`; AssertionError after `timeout` seconds."""
    deadline = time.monotonic() + timeout
    while True:
        run = c.get(f"{API}/runs/{run_id}").json()
        if run["status"] in until:
            return run
        assert time.monotonic() < deadline, f"run {run_id} still {run['status']}"
        time.sleep(0.02)


def problem(response: Any, status: int, code: str) -> dict:
    """The body of an error response, after checking its status, code and envelope."""
    assert response.status_code == status, response.text
    body = response.json()
    assert (body["status"], body["code"]) == (status, code)
    assert set(body) == {"type", "title", "status", "code", "detail", "problems", "location"}
    return body


def parse_sse(text: str) -> list[tuple[int, str, str]]:
    """(id, event, data) of every event in a server-sent event stream; comments skipped."""
    out = []
    for block in text.split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.split("\n")
                      if line and not line.startswith(":"))
        if fields:
            out.append((int(fields["id"]), fields["event"], fields["data"]))
    return out


def upload_files(folder: str) -> list[tuple[str, tuple[str, bytes]]]:
    """Every file under `folder` as multipart `files` parts named by their relative path."""
    parts = []
    for root, _, names in os.walk(folder):
        for name in sorted(names):
            path = os.path.join(root, name)
            rel = os.path.relpath(path, folder).replace(os.sep, "/")
            with open(path, "rb") as fh:
                parts.append(("files", (rel, fh.read())))
    return parts


def sleeping(ds: Any, specs: Any, emit: Any) -> list:
    """A job that never finishes on its own (RN-08)."""
    time.sleep(3600)
    return []


# --- Worker tasks of the isolation tests (run_isolated "service_helpers:<name>") ----------------

def sleep_task(payload: Any, emit: Any) -> None:
    time.sleep(payload["seconds"])


def exit_task(payload: Any, emit: Any) -> None:
    """Writes to stderr, then ends the process without a result."""
    import sys
    print("about to exit", file=sys.stderr, flush=True)
    os._exit(payload["code"])


def reader_error_task(payload: Any, emit: Any) -> None:
    from data.contracts import ReaderError
    emit("note", {"n": 1})
    raise ReaderError(payload["path"], payload["line"], payload["problem"])
