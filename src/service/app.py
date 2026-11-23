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
from core import planner, prospective
from core.types import AnalysisSpec, InvalidDataset, InvalidPlan, InvalidSpec
from data import export, manifest, plans, specs, store
from data.adapters import base
from data.adapters.build import discover, publish
from data.adapters.build.drafts import Draft, DraftRepository
from data.adapters.utils.discovery import DiscoveryError
from data.adapters.utils.spec import MAX_SPEC_BYTES
from data.contracts import DataError
from data.discovery import registry as discovery_modules

from . import __version__, convert, runner
from . import models as m
from .config import ServiceConfig
from .errors import (ApiError, Conflict, JobActive, LocalPathsDisabled, NotFound,
                     RequestInvalid, RunNotFinished, UploadInvalid, UploadTooLarge)
from .jobs import (BuilderJobs, InlineExecutor, JobManager, ProcessExecutor, WorkerLimits,
                   isolated_hooks, run_isolated)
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

`GET /jobs/{job_id}/events` streams an adapter-builder job the same way: `job.status`
(EventJobStatus), `stage.finished` (EventStageFinished), `check.finished` (EventCheckFinished),
`job.error` (EventJobError).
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


def _event_stream(log: EventLog, last_event_id: int | None,
                  after: int | None) -> StreamingResponse:
    return StreamingResponse(sse(log, max(last_event_id or 0, after or 0)),
                             media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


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
    for cls in (ApiError, DataError, InvalidSpec, InvalidDataset, InvalidPlan, Exception):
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
            events = [*m.EVENTS.values(), *m.JOB_EVENTS.values()]
            _, defs = models_json_schema([(cls, "serialization") for cls in events],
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
    """The service. `job_target` replaces `runner.run_specs` as the job (tests only). Stored
    adapters come from `config.adapter_home`; their Starlark runs only in workers."""
    config = config or ServiceConfig()
    registry = Registry()
    executor = ProcessExecutor() if config.executor == "process" else InlineExecutor()
    jobs = JobManager(registry, executor, config.max_concurrent_runs,
                      job_target or runner.run_specs)
    workspace = Workspace(config.workspace)
    limits = WorkerLimits.of(config)
    base.use_store(config.adapter_home, hooks=isolated_hooks(limits))
    home = base.repository().home
    drafts = DraftRepository(home, reserved=base.builtins())
    builder = BuilderJobs(registry, drafts, home, limits)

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
    app.state.drafts, app.state.builder = drafts, builder
    app.add_middleware(CORSMiddleware, allow_origins=list(config.cors_origins),
                       allow_methods=["*"], allow_headers=["*"])
    _add_error_handlers(app)
    app.include_router(_router(config, registry, jobs, workspace), prefix=API_PREFIX)
    app.include_router(_builder_router(config, registry, drafts, builder, limits),
                       prefix=API_PREFIX)
    app.include_router(_planning_router(), prefix=API_PREFIX)
    _with_event_schemas(app)
    return app


def _router(config: ServiceConfig, registry: Registry, jobs: JobManager,
            workspace: Workspace) -> APIRouter:
    router = APIRouter(responses=_errors(500))

    # --- Helpers -------------------------------------------------------------------------------

    def register(path: str, source: str, id: str, folder: str | None) -> m.Dataset:
        loaded = manifest.load(path)
        adapter = base.for_manifest(loaded)
        if getattr(adapter, "kind", None) == "stored":       # built in a worker (section 6)
            ds, report = run_isolated("build", {"manifest": loaded,
                                                "home": base.repository().home},
                                      WorkerLimits.of(config))
            build, hit = store.with_catalog(ds, report, adapter.name, adapter.version), False
        else:
            build, hit = store.cached_build(loaded, None)
        dto = convert.dataset(id, source, path, loaded, build, now())
        return registry.add_dataset(DatasetEntry(dto=dto, manifest=loaded, build=build,
                                                 build_hit=hit, workspace=folder))

    def build_specs(entry: DatasetEntry,
                    settings: m.AnalysisSettings) -> tuple[dict[str, Any], list[AnalysisSpec]]:
        """(effective settings, specs), each spec checked against the dataset by the planner."""
        analysis = convert.effective_settings(entry.manifest, settings)
        adapter = base.for_manifest(entry.manifest)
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
        # HEADERS also names the plan tables, which no run has.
        run_tables = [n for n in export.HEADERS if n not in export.PLAN_SCHEMAS]
        if name not in run_tables:
            raise NotFound(f"no table {name!r}; tables: {', '.join(run_tables)}")
        return succeeded(run_id).tables[name]

    # --- Service and adapters ------------------------------------------------------------------

    # TODO refactor this gigantic mess

    @router.get("/health", response_model=m.Health)
    def health() -> m.Health:
        return m.Health(api_version=__version__, core_version=core.__version__,
                        data_version=data.__version__)

    def adapter_info(name: str) -> m.StoredAdapterInfo:
        """A built-in adapter, or the latest version of a stored one."""
        if name in base.builtins():
            return convert.stored_adapter_info(base.get(name))
        ref = base.repository().latest(name)
        return convert.stored_adapter_info(base.get(name, ref.version), ref.published_at)

    @router.get("/adapters", response_model=list[m.StoredAdapterInfo])
    def list_adapters() -> list[m.StoredAdapterInfo]:
        """The built-in adapters and the latest version of every stored adapter, by name."""
        return [adapter_info(name) for name in base.known()]

    @router.get("/adapters/{name}", response_model=m.StoredAdapterInfo,
                responses=_errors(404, 422))
    def get_adapter(name: str) -> m.StoredAdapterInfo:
        if name not in base.known():
            raise NotFound(f"no adapter {name!r}; adapters: {', '.join(base.known())}")
        return adapter_info(name)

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
        return _event_stream(registry.get_run(run_id).events, last_event_id, after)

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


# --- Adapter builder (docs/ADAPTER_BUILDER_SPEC_CHANGES.md) --------------------------------------

def _builder_router(config: ServiceConfig, registry: Registry, drafts: DraftRepository,
                    builder: BuilderJobs, limits: WorkerLimits) -> APIRouter:
    router = APIRouter(responses=_errors(500))

    def stored_info(name: str, version: str) -> m.StoredAdapterInfo:
        ref = base.repository().ref(name, version)
        return convert.stored_adapter_info(base.get(name, version), ref.published_at)

    def stored_version(name: str, version: str) -> None:
        """NotFound unless (name, version) is published; Conflict for a built-in adapter."""
        if name in base.builtins():
            raise Conflict(f"{name!r} is a built-in adapter")
        if not any(r.version == version for r in base.repository().versions(name)):
            raise NotFound(f"no stored adapter {name} {version}")

    def draft_info(d: Draft) -> m.DraftInfo:
        """The DraftInfo of a draft, naming its running validation or discovery job (AC-46)."""
        job = registry.active_job(d.id)
        return convert.draft_info(d, None if job is None else m.JobRef(job_id=job.id,
                                                                        kind=job.kind))

    def idle(draft_id: str) -> None:
        """JobActive while a job of the draft runs (call under the registry's lock)."""
        busy = registry.active_job(draft_id)
        if busy is not None:
            raise JobActive(f"draft {draft_id!r} has a running job {busy.id!r}")

    def read_upload(upload: UploadFile) -> bytes:
        if _size(upload) > config.max_upload_bytes:
            raise UploadTooLarge(f"the upload has more than {config.max_upload_bytes} bytes")
        return upload.file.read()

    # --- Drafts --------------------------------------------------------------------------------

    @router.post("/adapter-drafts", status_code=201, response_model=m.DraftInfo,
                 responses=_errors(409, 422))
    def create_draft(body: m.CreateDraft) -> m.DraftInfo:
        base_ref = None if body.base is None else (body.base.name, body.base.version)
        return draft_info(drafts.create(body.name, body.version, base_ref,
                                        store=base.repository()))

    @router.get("/adapter-drafts", response_model=list[m.DraftInfo])
    def list_drafts() -> list[m.DraftInfo]:
        return [draft_info(d) for d in drafts.list()]

    @router.get("/adapter-drafts/{draft_id}", response_model=m.DraftInfo,
                responses=_errors(404, 422))
    def get_draft(draft_id: str) -> m.DraftInfo:
        return draft_info(drafts.get(draft_id))

    @router.patch("/adapter-drafts/{draft_id}", response_model=m.DraftInfo,
                  responses=_errors(404, 409, 422))
    def rename_draft(draft_id: str, body: m.RenameDraft) -> m.DraftInfo:
        return draft_info(drafts.rename(draft_id, body.name, body.version,
                                        store=base.repository()))

    @router.delete("/adapter-drafts/{draft_id}", status_code=204, response_class=Response,
                   responses=_errors(404, 409, 422))
    def delete_draft(draft_id: str) -> Response:
        with registry.lock:
            busy = registry.active_job(draft_id)
            if busy is not None:
                raise Conflict(f"draft {draft_id!r} has a running job {busy.id!r}")
            drafts.delete(draft_id)
        return Response(status_code=204)

    @router.get("/adapter-drafts/{draft_id}/files/{path:path}", response_model=m.FileContent,
                responses=_errors(404, 422))
    def get_draft_file(draft_id: str, path: str) -> m.FileContent:
        return m.FileContent(path=path, text=drafts.read_file(draft_id, path))

    @router.put("/adapter-drafts/{draft_id}/files/{path:path}", response_model=m.DraftInfo,
                responses=_errors(404, 409, 413, 422))
    def put_draft_file(draft_id: str, path: str, body: m.WriteFile) -> m.DraftInfo:
        size = len(body.text.encode("utf-8"))
        if size > MAX_SPEC_BYTES:
            raise UploadTooLarge(f"the file has {size} bytes; adapter.yaml and logic/ may hold "
                                 f"{MAX_SPEC_BYTES}")
        return draft_info(drafts.write_file(draft_id, path, body.text))

    @router.delete("/adapter-drafts/{draft_id}/files/{path:path}", response_model=m.DraftInfo,
                   responses=_errors(404, 409, 422))
    def delete_draft_file(draft_id: str, path: str) -> m.DraftInfo:
        return draft_info(drafts.delete_file(draft_id, path))

    @router.post("/adapter-drafts/{draft_id}/fixture", response_model=m.DraftInfo,
                 responses=_errors(404, 413, 422))
    def upload_fixture(draft_id: str,
                       files: Annotated[list[UploadFile], File()]) -> m.DraftInfo:
        drafts.path(draft_id)
        paths = upload_paths([f.filename for f in files])
        total = sum(_size(f) for f in files)
        if total > config.max_upload_bytes:
            raise UploadTooLarge(f"the upload has {total} bytes; the limit is "
                                 f"{config.max_upload_bytes}")
        return draft_info(drafts.replace_fixture(
            draft_id, [(rel, f.file.read()) for f, rel in zip(files, paths, strict=True)]))

    @router.post("/adapter-drafts/{draft_id}/validate", status_code=202, response_model=m.JobRef,
                 responses=_errors(404, 409, 422))
    def validate_draft(draft_id: str) -> m.JobRef:
        return m.JobRef(job_id=builder.validate(draft_id), kind="validate")

    @router.get("/adapter-drafts/{draft_id}/validation", response_model=m.ValidationReport,
                responses=_errors(404, 409, 422))
    def get_validation(draft_id: str) -> m.ValidationReport:
        found = drafts.validation(draft_id)
        if found is None:
            raise Conflict(f"draft {draft_id!r} has never been validated")
        return m.ValidationReport(**found["report"])

    @router.post("/adapter-drafts/{draft_id}/preview", response_model=m.FeaturePreview,
                 responses=_errors(404, 422))
    def preview_feature(draft_id: str, body: m.PreviewRequest) -> m.FeaturePreview:
        draft = drafts.get(draft_id)
        return convert.feature_preview(run_isolated(
            "preview", {"draft_dir": drafts.path(draft.id), "feature": body.feature,
                        "n_units": body.n_units, "home": drafts.home}, limits))

    @router.post("/adapter-drafts/{draft_id}/publish", status_code=201,
                 response_model=m.StoredAdapterInfo, responses=_errors(404, 409, 422))
    def publish_draft(draft_id: str) -> m.StoredAdapterInfo:
        ref = publish.publish_draft(drafts, draft_id, drafts.home)
        return stored_info(ref.name, ref.version)

    # --- Feature discovery (docs/DISCOVERY_SPEC_CHANGES.md) -----------------------------------

    testing = config.discovery_test_modules

    @router.get("/discovery/modules", response_model=list[m.DiscoveryModuleInfo])
    def list_discovery_modules() -> list[m.DiscoveryModuleInfo]:
        return [convert.discovery_module_info(module)
                for module in discovery_modules.modules(testing=testing).values()]

    @router.put("/adapter-drafts/{draft_id}/discovery-data", response_model=m.DraftInfo,
                responses=_errors(404, 409, 413, 422))
    def put_discovery_data(draft_id: str,
                           files: Annotated[list[UploadFile], File()]) -> m.DraftInfo:
        """Replace the draft's discovery data (manifest.toml at the root, as for a fixture)."""
        drafts.path(draft_id)
        paths = upload_paths([f.filename for f in files])
        total = sum(_size(f) for f in files)
        if total > config.discovery_max_bytes:
            raise DiscoveryError("PAYLOAD_TOO_LARGE", [
                f"the discovery data have {total} bytes; the limit is "
                f"{config.discovery_max_bytes}"])
        with registry.lock:
            idle(draft_id)
        return draft_info(discover.replace_data(
            drafts, draft_id, [(rel, f.file) for f, rel in zip(files, paths, strict=True)],
            config.discovery_max_bytes))

    @router.delete("/adapter-drafts/{draft_id}/discovery-data", response_model=m.DraftInfo,
                   responses=_errors(404, 409, 422))
    def delete_discovery_data(draft_id: str) -> m.DraftInfo:
        """Remove the draft's discovery data; applied features and runs stay."""
        with registry.lock:
            idle(draft_id)
            return draft_info(discover.delete_data(drafts, draft_id))

    @router.post("/adapter-drafts/{draft_id}/discover", status_code=202, response_model=m.JobRef,
                 responses=_errors(404, 409, 422))
    def discover_draft(draft_id: str, body: m.DiscoveryRequest) -> m.JobRef:
        """Start a discovery job; the request is checked first (PARAMS_INVALID, ...)."""
        drafts.get(draft_id)
        if body.scheme.type == "insample":
            raise DiscoveryError("SCHEME_NOT_ALLOWED", [
                "scheme.type: insample is for the calibration suite only"])
        module = discovery_modules.get_discovery_module(body.module, testing=testing)
        request = convert.discovery_request(body)
        discover.check_request(drafts.path(draft_id), module, request)
        return m.JobRef(job_id=builder.discover(draft_id, body.module, request, testing),
                        kind="discover")

    @router.get("/adapter-drafts/{draft_id}/discovery", response_model=m.DiscoveryState,
                responses=_errors(404, 422))
    def get_discovery(draft_id: str) -> m.DiscoveryState:
        return convert.discovery_state(discover.discovery_state(drafts, draft_id))

    @router.get("/adapter-drafts/{draft_id}/discovery/runs/{run_id}",
                response_model=m.RunDetail, responses=_errors(404, 422))
    def get_discovery_run(draft_id: str, run_id: str) -> m.RunDetail:
        return convert.run_detail(discover.run_detail(drafts, draft_id, run_id))

    @router.post("/adapter-drafts/{draft_id}/discovery/runs/{run_id}/apply",
                 response_model=m.DraftInfo, responses=_errors(404, 409, 422))
    def apply_discovery_run(draft_id: str, run_id: str, body: m.ApplyDiscovery) -> m.DraftInfo:
        """Write the selected candidates of the run into the draft, replacing the applied
        run's."""
        with registry.lock:
            idle(draft_id)
            return draft_info(discover.apply_run(drafts, draft_id, run_id,
                                                 convert.selection(body.selection),
                                                 body.name_prefix))

    @router.delete("/adapter-drafts/{draft_id}/discovery", response_model=m.DraftInfo,
                   responses=_errors(404, 409, 422))
    def clear_discovery(draft_id: str) -> m.DraftInfo:
        """Remove the discovered features, catalog entries and discovery block."""
        with registry.lock:
            idle(draft_id)
            return draft_info(discover.clear_discovery(drafts, draft_id))

    @router.get("/jobs/{job_id}/events", response_class=StreamingResponse,
                responses={200: SSE_RESPONSE, **_errors(404, 422)})
    def job_events(job_id: str,
                   last_event_id: Annotated[int | None, Header()] = None,
                   after: Annotated[int | None, Query(ge=0)] = None) -> StreamingResponse:
        return _event_stream(registry.get_job(job_id).events, last_event_id, after)

    # --- Stored adapters -----------------------------------------------------------------------

    @router.get("/adapters/{name}/versions", response_model=list[m.StoredAdapterInfo],
                responses=_errors(404, 422))
    def list_versions(name: str) -> list[m.StoredAdapterInfo]:
        if name in base.builtins():
            return [convert.stored_adapter_info(base.get(name))]
        refs = base.repository().versions(name)
        if not refs:
            raise NotFound(f"no adapter {name!r}; adapters: {', '.join(base.known())}")
        return [stored_info(r.name, r.version) for r in refs]

    @router.get("/adapters/{name}/{version}/export", response_class=Response,
                responses={200: {"description": "The published directory as a zip",
                                 "content": {"application/zip": {"schema": {
                                     "type": "string", "format": "binary"}}}},
                           **_errors(404, 409, 422)})
    def export_adapter(name: str, version: str) -> Response:
        stored_version(name, version)
        data = publish.export_zip(drafts.home, name, version)
        return Response(data, media_type="application/zip", headers={
            "Content-Disposition": f'attachment; filename="{name}-{version}.zip"'})

    @router.post("/adapters/import", status_code=201, response_model=m.DraftInfo,
                 responses=_errors(413, 422))
    def import_adapter(file: Annotated[UploadFile, File()]) -> m.DraftInfo:
        return draft_info(publish.import_zip(read_upload(file), drafts))

    @router.delete("/adapters/{name}/{version}", status_code=204, response_class=Response,
                   responses=_errors(404, 409, 422))
    def delete_adapter(name: str, version: str) -> Response:
        stored_version(name, version)
        with registry.lock:             # no dataset can register meanwhile with this version
            used = registry.datasets_using(name, version)
            if used:
                raise Conflict(f"{name} {version} is used by registered datasets: "
                               + ", ".join(used))
            publish.delete(drafts.home, name, version)
        return Response(status_code=204)

    return router


# Plans are the first core work in request threads (the analysis runs in worker processes),
# and the core's design and layout caches are not thread-safe: one plan at a time.
_PLAN_LOCK = threading.Lock()


def _planning_router() -> APIRouter:
    """Experiment planning: answered in the request thread, with no dataset, adapter, worker
    or stored state. Every number of a plan is a cell of `data.export.plan_tables`."""
    router = APIRouter(responses=_errors(500))

    @router.get("/plan-presets", response_model=list[m.PresetInfo])
    def list_plan_presets() -> list[m.PresetInfo]:
        return [convert.preset_info(p) for p in plans.PRESETS.values()]

    @router.post("/plans", response_model=m.PlanResponse, responses=_errors(422))
    def create_plan(body: m.PlanRequestBody) -> m.PlanResponse:
        req = plans.resolve(body.model_dump(exclude_unset=True))
        if req.spec.n_sim > 0:
            raise InvalidPlan([("question.n_sim: simulation is not offered by the service in "
                                "v1; use python -m data.plan")])
        with _PLAN_LOCK:
            result = prospective.run(req.scenario, req.spec)
        return convert.plan_response(plans.plan_id(req), export.plan_tables(result, req))

    return router

