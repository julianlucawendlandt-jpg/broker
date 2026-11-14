"""Layer 3: the FastAPI application, `create_app(config)`.

Routes under /api/v1, the mapping of every error to a `Problem`, CORS, the server-sent event
stream of a run, and the OpenAPI schema extended by the event schemas. Endpoints are plain
functions, so FastAPI runs them (and the builds they do) in its thread pool.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import APIRouter, FastAPI, File, Header, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.routing import APIRoute
from pydantic.json_schema import models_json_schema
from starlette.exceptions import HTTPException as StarletteHTTPException

import core
import data
from core import planner
from core.types import AnalysisSpec, InvalidDataset, InvalidSpec
from data import export, manifest, specs, store
from data.adapters import base
from data.contracts import DataError

from . import __version__, convert, runner
from . import models as m
from .config import ServiceConfig
from .errors import (ApiError, LocalPathsDisabled, NotFound, RequestInvalid, RunNotFinished,
                     UploadInvalid, UploadTooLarge)
from .jobs import InlineExecutor, JobManager, ProcessExecutor
from .registry import DatasetEntry, EventLog, Registry, RunEntry, now

API_PREFIX = "/api/v1"
MANIFEST = "manifest.toml"
KEEPALIVE_SECONDS = 15.0
DESCRIPTION = """\
Local API of the recoverability analysis (core and data module). No authentication; binds to
127.0.0.1 by default.

`GET /runs/{run_id}/events` is a server-sent event stream. Event names and the schemas of their
`data`: `run.status` (EventRunStatus), `task.finished` (EventTaskFinished), `spec.finished`
(EventSpecFinished), `run.error` (EventRunError). Ids are 1, 2, ... within a run. To resume,
send the last id seen as the `Last-Event-ID` header (a reconnecting browser does) or as the
`after` query parameter (a new browser `EventSource` cannot set headers); with both, the larger
counts.
"""
SSE_RESPONSE = {"description": "Server-sent events, ending after the terminal run.status",
                "content": {"text/event-stream": {"schema": {"type": "string"}}}}
TSV_RESPONSE = {"description": "The table as TSV, as `data.export.write` writes it",
                "content": {"text/tab-separated-values": {"schema": {"type": "string"}}}}


def _errors(*statuses: int) -> dict[int | str, dict[str, Any]]:
    return {s: {"model": m.Problem} for s in statuses}


def _operation_id(route: APIRoute) -> str:
    return route.name


# --- Uploads -----------------------------------------------------------------------------------

class Workspace:
    """The folder uploads are unpacked into: the configured folder, or a temporary folder made
    on first use and removed by `close()`."""

    def __init__(self, configured: str | None):
        self._configured, self._path = configured, None
        self._lock = threading.Lock()

    @property
    def path(self) -> str:
        with self._lock:
            if self._path is None:
                self._path = self._configured or tempfile.mkdtemp(prefix="analysis-service-")
                os.makedirs(self._path, exist_ok=True)
            return self._path

    def close(self) -> None:
        with self._lock:
            if self._path is not None and self._configured is None:
                shutil.rmtree(self._path, ignore_errors=True)
            self._path = None


def upload_paths(names: Sequence[str | None]) -> list[str]:
    """The relative paths of the uploaded files, "\\" read as "/". UploadInvalid listing every
    missing, absolute or drive-qualified name, every name with an empty, "." or ".." segment,
    every duplicate (ignoring case) and a missing manifest.toml at the root."""
    problems, paths = [], []
    for name in names:
        if not name:
            problems.append("a file has no filename")
            continue
        path = name.replace("\\", "/")
        if path.startswith("/") or ":" in path:
            problems.append(f"{name!r} is not a relative path")
        elif any(part in ("", ".", "..") for part in path.split("/")):
            problems.append(f"{name!r} has an empty, '.' or '..' segment")
        else:
            paths.append(path)
    same: dict[str, list[str]] = {}
    for path in paths:
        same.setdefault(path.casefold(), []).append(path)
    problems += [f"{group[0]!r} is uploaded more than once" for group in same.values()
                 if len(group) > 1]
    if MANIFEST not in paths:
        problems.append(f"no {MANIFEST} at the root of the upload")
    if problems:
        raise UploadInvalid("the upload is invalid", problems)
    return paths


def _size(upload: UploadFile) -> int:
    upload.file.seek(0, os.SEEK_END)
    size = upload.file.tell()
    upload.file.seek(0)
    return size


# --- Event stream ------------------------------------------------------------------------------

def sse(log: EventLog, last_id: int, keepalive: float = KEEPALIVE_SECONDS) -> Iterator[str]:
    """Every event with id > last_id, then live events, as server-sent events; a comment line
    while nothing happens; ends once the log is closed and sent."""
    while True:
        events, closed = log.after(last_id, keepalive)
        for e in events:
            yield f"id: {e.id}\nevent: {e.event}\ndata: {json.dumps(e.data)}\n\n"
            last_id = e.id
        if closed and not events:
            return
        if not events:
            yield ": keepalive\n\n"


# --- Errors ------------------------------------------------------------------------------------

def _problem_response(problem: m.Problem, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(problem.model_dump(), status_code=problem.status, headers=headers)


def _on_error(request: Request, exc: Exception) -> JSONResponse:
    return _problem_response(convert.problem(exc))


def _on_invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
    lines = []
    for error in exc.errors():
        loc = ".".join(str(p) for p in error.get("loc", ()) if p != "body")
        lines.append(f"{loc}: {error['msg']}" if loc else str(error["msg"]))
    return _problem_response(convert.problem(RequestInvalid("the request is invalid", lines)))


def _on_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    error = (NotFound(f"no route {request.url.path!r}") if exc.status_code == 404 else
             RequestInvalid(str(exc.detail), status=exc.status_code))
    return _problem_response(convert.problem(error), headers=exc.headers)


def _add_error_handlers(app: FastAPI) -> None:
    for cls in (ApiError, DataError, InvalidSpec, InvalidDataset, Exception):
        app.add_exception_handler(cls, _on_error)
    app.add_exception_handler(RequestValidationError, _on_invalid_request)
    app.add_exception_handler(StarletteHTTPException, _on_http_error)


# --- OpenAPI -----------------------------------------------------------------------------------

def _with_event_schemas(app: FastAPI) -> None:
    """Make `app.openapi()` add the event data schemas (m.EVENTS) to components.schemas."""
    generate = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            schema = generate()
            _, defs = models_json_schema([(cls, "serialization") for cls in m.EVENTS.values()],
                                         ref_template="#/components/schemas/{model}")
            components = schema.setdefault("components", {}).setdefault("schemas", {})
            for name, definition in defs.get("$defs", {}).items():
                if components.setdefault(name, definition) != definition:
                    raise RuntimeError(f"event schema {name!r} differs from the API's schema")
        return app.openapi_schema

    app.openapi = openapi       # type: ignore[method-assign]


# --- The application ---------------------------------------------------------------------------

def create_app(config: ServiceConfig | None = None, *,
               job_target: runner.Target | None = None) -> FastAPI:
    """The service. `job_target` replaces `runner.run_specs` as the job (tests only)."""
    config = config or ServiceConfig()
    registry = Registry()
    executor = ProcessExecutor() if config.executor == "process" else InlineExecutor()
    jobs = JobManager(registry, executor, config.max_concurrent_runs,
                      job_target or runner.run_specs)
    workspace = Workspace(config.workspace)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            jobs.shutdown()
            workspace.close()

    app = FastAPI(title="Analysis service", version=__version__, description=DESCRIPTION,
                  lifespan=lifespan, generate_unique_id_function=_operation_id)
    app.state.config, app.state.registry = config, registry
    app.state.jobs, app.state.workspace = jobs, workspace
    app.add_middleware(CORSMiddleware, allow_origins=list(config.cors_origins),
                       allow_methods=["*"], allow_headers=["*"])
    _add_error_handlers(app)
    app.include_router(_router(config, registry, jobs, workspace), prefix=API_PREFIX)
    _with_event_schemas(app)
    return app


def _router(config: ServiceConfig, registry: Registry, jobs: JobManager,
            workspace: Workspace) -> APIRouter:
    router = APIRouter(responses=_errors(500))

    # --- Helpers -------------------------------------------------------------------------------

    def register(path: str, source: str, id: str, folder: str | None) -> m.Dataset:
        loaded = manifest.load(path)
        build, hit = store.cached_build(loaded, None)
        dto = convert.dataset(id, source, path, loaded, build, now())
        return registry.add_dataset(DatasetEntry(dto=dto, manifest=loaded, build=build,
                                                 build_hit=hit, workspace=folder))

    def build_specs(entry: DatasetEntry,
                    settings: m.AnalysisSettings) -> tuple[dict[str, Any], list[AnalysisSpec]]:
        """(effective settings, specs), each spec checked against the dataset by the planner."""
        analysis = convert.effective_settings(entry.manifest, settings)
        adapter = base.get(entry.manifest.adapter)
        built = specs.build(entry.build.dataset, entry.build.catalog, adapter.analysis_defaults,
                            analysis)
        for spec in built:
            planner.check_preconditions(entry.build.dataset, spec)
        return analysis, built

    def succeeded(run_id: str) -> RunEntry:
        with registry.lock:
            entry = registry.get_run(run_id)
            if entry.dto.status != "SUCCEEDED":
                raise RunNotFinished(f"run {run_id!r} is {entry.dto.status}; results exist "
                                     "once it has SUCCEEDED")
            return entry

    def table(run_id: str, name: str) -> list[tuple[str, ...]]:
        if name not in export.HEADERS:
            raise NotFound(f"no table {name!r}; tables: {', '.join(export.HEADERS)}")
        return succeeded(run_id).tables[name]

    # --- Service and adapters ------------------------------------------------------------------

    # TODO refactor this gigantic mess

    @router.get("/health", response_model=m.Health)
    def health() -> m.Health:
        return m.Health(api_version=__version__, core_version=core.__version__,
                        data_version=data.__version__)

    @router.get("/adapters", response_model=list[m.AdapterInfo])
    def list_adapters() -> list[m.AdapterInfo]:
        return [convert.adapter_info(base.get(name)) for name in base.known()]

    @router.get("/adapters/{name}", response_model=m.AdapterInfo, responses=_errors(404, 422))
    def get_adapter(name: str) -> m.AdapterInfo:
        if name not in base.known():
            raise NotFound(f"no adapter {name!r}; adapters: {', '.join(base.known())}")
        return convert.adapter_info(base.get(name))

    # --- Datasets ------------------------------------------------------------------------------

    @router.post("/datasets", status_code=201, response_model=m.Dataset,
                 responses=_errors(403, 422))
    def register_dataset(body: m.RegisterDataset) -> m.Dataset:
        if not config.allow_local_paths:
            raise LocalPathsDisabled("registering a dataset by its path is disabled; "
                                     "upload its files instead")
        return register(body.manifest_path, "PATH", registry.new_id("ds_"), None)

    @router.post("/datasets/upload", status_code=201, response_model=m.Dataset,
                 responses=_errors(413, 422))
    def upload_dataset(files: Annotated[list[UploadFile], File()]) -> m.Dataset:
        paths = upload_paths([f.filename for f in files])
        total = sum(_size(f) for f in files)
        if total > config.max_upload_bytes:
            raise UploadTooLarge(f"the upload has {total} bytes; the limit is "
                                 f"{config.max_upload_bytes}")
        id = registry.new_id("ds_")
        folder = os.path.join(workspace.path, "uploads", id)
        try:
            for upload, rel in zip(files, paths, strict=True):
                target = os.path.join(folder, *rel.split("/"))
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with open(target, "wb") as out:
                    shutil.copyfileobj(upload.file, out)
            return register(os.path.join(folder, MANIFEST), "UPLOAD", id, folder)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise

    @router.get("/datasets", response_model=list[m.Dataset])
    def list_datasets() -> list[m.Dataset]:
        return registry.list_datasets()

    @router.get("/datasets/{dataset_id}", response_model=m.Dataset, responses=_errors(404, 422))
    def get_dataset(dataset_id: str) -> m.Dataset:
        return registry.dataset_dto(dataset_id)

    @router.delete("/datasets/{dataset_id}", status_code=204, response_class=Response,
                   responses=_errors(404, 409, 422))
    def delete_dataset(dataset_id: str) -> Response:
        entry = registry.remove_dataset(dataset_id)
        if entry.workspace is not None:
            shutil.rmtree(entry.workspace, ignore_errors=True)
        return Response(status_code=204)

    @router.post("/datasets/{dataset_id}/preview", response_model=m.SpecPreview,
                 responses=_errors(404, 422))
    def preview_specs(dataset_id: str, settings: m.AnalysisSettings) -> m.SpecPreview:
        _, built = build_specs(registry.get_dataset(dataset_id), settings)
        infos = [convert.spec_info(s) for s in built]
        return m.SpecPreview(specs=infos, n_tasks=sum(i.n_tasks for i in infos))

    # --- Runs ----------------------------------------------------------------------------------

    @router.post("/runs", status_code=202, response_model=m.Run, responses=_errors(404, 422))
    def create_run(body: m.CreateRun) -> m.Run:
        entry = registry.get_dataset(body.dataset)
        analysis, built = build_specs(entry, body.settings)
        dto = m.Run(id=registry.new_id("run_"), dataset=body.dataset, status="QUEUED",
                    settings=export.jsonable(analysis),
                    spec_ids=[specs.spec_id(s) for s in built],
                    progress=m.Progress(specs_total=len(built),
                                        tasks_total=sum(convert.n_tasks(s) for s in built)),
                    created_at=now())
        registry.add_run(RunEntry(dto=dto, dataset=entry, specs=tuple(built)))
        return jobs.submit(dto.id)

    @router.get("/runs", response_model=list[m.Run], responses=_errors(422))
    def list_runs(dataset: str | None = None) -> list[m.Run]:
        return registry.list_runs(dataset)

    @router.get("/runs/{run_id}", response_model=m.Run, responses=_errors(404, 422))
    def get_run(run_id: str) -> m.Run:
        return registry.run_dto(run_id)

    @router.get("/runs/{run_id}/events", response_class=StreamingResponse,
                responses={200: SSE_RESPONSE, **_errors(404, 422)})
    def run_events(run_id: str,
                   last_event_id: Annotated[int | None, Header()] = None,
                   after: Annotated[int | None, Query(ge=0)] = None) -> StreamingResponse:
        log = registry.get_run(run_id).events
        last_id = max(last_event_id or 0, after or 0)
        return StreamingResponse(sse(log, last_id), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache",
                                          "X-Accel-Buffering": "no"})

    @router.post("/runs/{run_id}/cancel", response_model=m.Run, responses=_errors(404, 409, 422))
    def cancel_run(run_id: str) -> m.Run:
        return jobs.cancel(run_id)

    # --- Results -------------------------------------------------------------------------------

    @router.get("/runs/{run_id}/verdicts", response_model=list[m.Verdict],
                responses=_errors(404, 409, 422))
    def get_verdicts(run_id: str) -> list[m.Verdict]:
        return convert.verdicts(succeeded(run_id).results)

    @router.get("/runs/{run_id}/tables", response_model=list[m.TableInfo],
                responses=_errors(404, 409, 422))
    def list_tables(run_id: str) -> list[m.TableInfo]:
        return convert.table_infos(succeeded(run_id).tables)

    # Registered before /tables/{name}, which would otherwise match "<name>.tsv".
    @router.get("/runs/{run_id}/tables/{name}.tsv", response_class=Response,
                responses={200: TSV_RESPONSE, **_errors(404, 409, 422)})
    def get_table_tsv(run_id: str, name: str) -> Response:
        text = export.tsv_text(name, table(run_id, name))
        return Response(text.encode("utf-8"), media_type="text/tab-separated-values",
                        headers={"Content-Disposition": f'attachment; filename="{name}.tsv"'})

    @router.get("/runs/{run_id}/tables/{name}", response_model=m.TablePage,
                responses=_errors(404, 409, 422))
    def get_table(run_id: str, name: str, offset: Annotated[int, Query(ge=0)] = 0,
                  limit: Annotated[int, Query(ge=1, le=5000)] = 500) -> m.TablePage:
        rows = table(run_id, name)
        return m.TablePage(name=name, columns=list(export.HEADERS[name]),
                           rows=[list(r) for r in rows[offset:offset + limit]],
                           offset=offset, limit=limit, total=len(rows))

    @router.get("/runs/{run_id}/record", response_model=dict[str, Any],
                responses=_errors(404, 409, 422))
    def get_record(run_id: str) -> dict[str, Any]:
        return succeeded(run_id).record

    return router
