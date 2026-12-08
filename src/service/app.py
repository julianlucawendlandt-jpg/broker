"""Layer 3: the FastAPI application, `create_app(config)`.

Routes under /api/v1, the mapping of every error to a `Problem`, CORS, the server-sent event
streams of runs, jobs and pulls, and the OpenAPI schema extended by the event schemas.
Endpoints are plain functions, so FastAPI runs them (and the builds they do) in its thread
pool; only the streaming file upload is `async`. `create_app` touches no disk and no database:
the storage opens when the application starts (service.runtime).
"""
from __future__ import annotations

import json
import os
import threading
import urllib.parse
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import asynccontextmanager
from typing import Annotated, Any, BinaryIO

import anyio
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
from data import discovery_runs, export, learned, materialize, plans, specs, stepdiscovery
from data.adapters import base
from data.adapters.build import publish
from data.adapters.build.drafts import Draft
from data.adapters.utils.discovery import DiscoveryError
from data.adapters.utils.spec import MAX_SPEC_BYTES
from data.contracts import DataError
from data.discovery import registry as discovery_modules
from data.features import base as feature_specs
from data.features import build as feature_build
from data.features import load as feature_load
from sources.errors import SourceError
from storage.errors import RelpathError, StorageError, TooLarge
from storage.paths import MANIFEST, check_relpaths

from . import __version__, convert, runner
from . import models as m
from .config import ServiceConfig
from .errors import (
    ApiError,
    Conflict,
    JobActive,
    NotFound,
    ProblemError,
    RequestInvalid,
    RunNotFinished,
    UploadInvalid,
    UploadTooLarge,
)
from .jobs import InlineExecutor, JobManager, ProcessExecutor, WorkerLimits, homes, run_isolated
from .registry import DatasetEntry, EventLog, Registry, RunEntry, now
from .runtime import Runtime

API_PREFIX = "/api/v1"
KEEPALIVE_SECONDS = 15.0
CHUNK = 1 << 20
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

`GET /pulls/{pull_id}/events` streams a pull the same way: `pull.status` (EventPullStatus),
`pull.progress` (EventPullProgress), `pull.error` (EventPullError). For a pull started before
the service last restarted, it sends the terminal `pull.status` only.

Data persist as snapshots: create one, `PUT` its files, commit it, then register it as a
dataset with `POST /datasets {snapshot_id}`. Datasets and runs live in memory and are gone
after a restart; snapshots, sources and pulls are not.
"""
SSE_RESPONSE = {"description": "Server-sent events, ending after the terminal run.status",
                "content": {"text/event-stream": {"schema": {"type": "string"}}}}
PULL_SSE_RESPONSE = {**SSE_RESPONSE,
                     "description": "Server-sent events, ending after the terminal pull.status"}
TSV_RESPONSE = {"description": "The table as TSV, as `data.export.write` writes it",
                "content": {"text/tab-separated-values": {"schema": {"type": "string"}}}}
BINARY = {"schema": {"type": "string", "format": "binary"}}
FILE_RESPONSE = {"description": "The file's bytes; `ETag` is its digest",
                 "content": {"application/octet-stream": BINARY}}
FILE_BODY = {"requestBody": {"required": True,
                             "content": {"application/octet-stream": BINARY}}}


def _errors(*statuses: int) -> dict[int | str, dict[str, Any]]:
    return {s: {"model": m.Problem} for s in statuses}


def _operation_id(route: APIRoute) -> str:
    return route.name


# --- Uploads -----------------------------------------------------------------------------------

def _event_stream(log: EventLog, last_event_id: int | None,
                  after: int | None) -> StreamingResponse:
    return StreamingResponse(sse(log, max(last_event_id or 0, after or 0)),
                             media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def upload_paths(names: Sequence[str | None]) -> list[str]:
    """The relative paths of the uploaded files, by the rules of `storage.paths.check_relpaths`
    ("\\" read as "/"), with manifest.toml at the root. UploadInvalid listing every
    problem."""
    try:
        paths, problems = check_relpaths(names), []
    except RelpathError as err:
        paths = [name.replace("\\", "/") for name in names if name]
        problems = list(err.problems)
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


def _attachment(relpath: str) -> str:
    """The Content-Disposition of a download named by the relpath's last segment."""
    return "attachment; filename*=UTF-8''" + urllib.parse.quote(relpath.rsplit("/", 1)[-1],
                                                                 safe="")


def _read(fh: BinaryIO) -> Iterator[bytes]:
    with fh:
        yield from iter(lambda: fh.read(CHUNK), b"")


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
    for cls in (ApiError, ProblemError, DataError, InvalidSpec, InvalidDataset, InvalidPlan,
                StorageError, SourceError, Exception):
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
            events = [*m.EVENTS.values(), *m.JOB_EVENTS.values(), *m.PULL_EVENTS.values()]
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
    """The service. `job_target` replaces `runner.run_specs` as the job (tests only). The data
    root, the database and the stored adapters (`config.resolved_adapter_home()`) open when
    the application starts; stored adapters' Starlark runs only in workers."""
    config = config or ServiceConfig()
    registry = Registry()
    executor = ProcessExecutor() if config.executor == "process" else InlineExecutor()
    jobs = JobManager(registry, executor, config.max_concurrent_runs,
                      job_target or runner.run_specs)
    limits = WorkerLimits.of(config)
    runtime = Runtime(config, registry, limits)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        runtime.start()
        try:
            yield
        finally:
            try:
                jobs.shutdown()
            finally:
                runtime.stop()

    app = FastAPI(title="Analysis service", version=__version__, description=DESCRIPTION,
                  lifespan=lifespan, generate_unique_id_function=_operation_id)
    app.state.config, app.state.registry = config, registry
    app.state.jobs, app.state.runtime = jobs, runtime
    app.add_middleware(CORSMiddleware, allow_origins=list(config.cors_origins),
                       allow_methods=["*"], allow_headers=["*"])
    _add_error_handlers(app)
    app.include_router(_router(registry, jobs, runtime), prefix=API_PREFIX)
    app.include_router(_storage_router(config, runtime), prefix=API_PREFIX)
    app.include_router(_builder_router(config, registry, runtime, limits), prefix=API_PREFIX)
    app.include_router(_planning_router(), prefix=API_PREFIX)
    _with_event_schemas(app)
    return app


def _router(registry: Registry, jobs: JobManager, runtime: Runtime) -> APIRouter:
    router = APIRouter(responses=_errors(500))

    # --- Helpers -------------------------------------------------------------------------------

    def build_specs(entry: DatasetEntry, settings: m.AnalysisSettings,
                    build: Any = None) -> tuple[dict[str, Any], list[AnalysisSpec]]:
        """(effective settings, specs) on `build` (the dataset's own if None), each spec
        checked against the dataset by the planner."""
        build = build or entry.build
        analysis = convert.effective_settings(entry.manifest, settings)
        built = specs.build(build.dataset, build.catalog, materialize.build_defaults(build),
                            analysis, dict(build.roles) or None)
        for spec in built:
            planner.check_preconditions(build.dataset, spec)
        return analysis, built

    def build_of(entry: DatasetEntry, features: m.FeatureSelection | None) -> tuple[Any, Any]:
        """(BuildResult, hit) of the dataset with the requested features."""
        return runtime.snapshots.build_for(entry, convert.feature_selection(features))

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
                 responses=_errors(404, 409, 422))
    def register_dataset(body: m.RegisterDataset) -> m.Dataset:
        """Register a COMMITTED snapshot as a dataset (normally a cache hit when it was
        registered before)."""
        return runtime.snapshots.register(body.snapshot_id, body.label)

    @router.post("/datasets/upload", status_code=201, response_model=m.Dataset,
                 responses=_errors(413, 422))
    def upload_dataset(files: Annotated[list[UploadFile], File()]) -> m.Dataset:
        """Create a snapshot of the files, commit and register it in one call; a failed call
        leaves no snapshot."""
        paths = upload_paths([f.filename for f in files])
        return runtime.snapshots.upload(
            [(rel, f.file) for rel, f in zip(paths, files, strict=True)], None)

    @router.get("/datasets", response_model=list[m.Dataset])
    def list_datasets() -> list[m.Dataset]:
        return registry.list_datasets()

    @router.get("/datasets/{dataset_id}", response_model=m.Dataset, responses=_errors(404, 422))
    def get_dataset(dataset_id: str) -> m.Dataset:
        return registry.dataset_dto(dataset_id)

    @router.delete("/datasets/{dataset_id}", status_code=204, response_class=Response,
                   responses=_errors(404, 409, 422))
    def delete_dataset(dataset_id: str) -> Response:
        """Remove the registration and its runs; the snapshot stays (DELETE /snapshots/{id})."""
        with registry.lock:
            busy = registry.active_job(dataset_id)
            if busy is not None:
                raise JobActive(f"dataset {dataset_id!r} has a running job {busy.id!r}")
            registry.remove_dataset(dataset_id)
        return Response(status_code=204)

    @router.post("/datasets/{dataset_id}/preview", response_model=m.SpecPreview,
                 responses=_errors(404, 422))
    def preview_specs(dataset_id: str, body: m.PreviewSpecs) -> m.SpecPreview:
        """The specs a run with these settings (and features) would make."""
        entry = registry.get_dataset(dataset_id)
        settings = m.AnalysisSettings(**body.model_dump(exclude_unset=True,
                                                        exclude={"features"}))
        build, _ = build_of(entry, body.features)
        _, built = build_specs(entry, settings, build)
        infos = [convert.spec_info(s) for s in built]
        return m.SpecPreview(specs=infos, n_tasks=sum(i.n_tasks for i in infos))

    # --- Feature specs and learned sets (separation spec 8) --------------------------------------

    def is_default(spec: Any) -> bool:
        try:
            return feature_specs.default_for(base.get(spec.adapter)).name == spec.name
        except DataError:
            return False

    def spec_infos() -> list[m.FeatureSpecInfo]:
        found: dict[tuple[str, str], Any] = {}
        for name in feature_specs.known():
            spec = feature_specs.get(name)
            found[(spec.name, str(spec.version))] = spec
        for adapter_name in base.known():
            if adapter_name in base.builtins():
                adapter = base.get(adapter_name)
            else:
                adapter = base.get(adapter_name, base.repository().latest(adapter_name).version)
            embedded = feature_specs.embedded_of(adapter)
            if embedded is not None:
                found[(embedded.name, str(embedded.version))] = embedded
        return [convert.feature_spec_info(s, is_default(s), published_at(s))
                for _, s in sorted(found.items())]

    def published_at(spec: Any) -> str | None:
        if feature_specs.kind(spec) != "stored":
            return None
        return feature_load.repository().ref(spec.name, str(spec.version)).published_at

    @router.get("/feature-specs", response_model=list[m.FeatureSpecInfo], responses=_errors(422))
    def list_feature_specs(adapter: str | None = None) -> list[m.FeatureSpecInfo]:
        """Every feature spec (the built-in presets, the embedded spec of each v1 stored
        adapter, the stored ones at their latest version), of `adapter` if given."""
        return [i for i in spec_infos() if adapter is None or i.adapter == adapter]

    @router.get("/feature-specs/{name}", response_model=m.FeatureSpecInfo,
                responses=_errors(404, 422))
    def get_feature_spec(name: str, version: str | None = None) -> m.FeatureSpecInfo:
        spec = feature_specs.get(name, version)
        return convert.feature_spec_info(spec, is_default(spec), published_at(spec))

    @router.get("/learned-sets", response_model=list[m.LearnedSetInfo], responses=_errors(422))
    def list_learned_sets(adapter: str | None = None) -> list[m.LearnedSetInfo]:
        return [convert.learned_set_info(ls) for ls in learned.list_sets(adapter)]

    @router.get("/learned-sets/{set_id}", response_model=m.LearnedSetInfo,
                responses=_errors(404, 422))
    def get_learned_set(set_id: str) -> m.LearnedSetInfo:
        try:
            return convert.learned_set_info(learned.load(set_id))
        except learned.LearnedSetNotFound:
            raise NotFound(f"no learned set {set_id!r}") from None

    # --- Exploration (separation spec 7.1, 7.5; outcome-blind) ------------------------------

    @router.get("/datasets/{dataset_id}/profile", response_model=m.DatasetProfile,
                responses=_errors(404, 422))
    def get_profile(dataset_id: str) -> m.DatasetProfile:
        """Units, groups, replicates, the load QC and every unit field: no per-position counts,
        no outcome, no feature (I-2)."""
        entry = registry.get_dataset(dataset_id)
        return convert.dataset_profile(entry.exploration[1], entry.manifest.dataset_id)

    @router.get("/datasets/{dataset_id}/units", response_model=m.UnitPage,
                responses=_errors(404, 422))
    def get_units(dataset_id: str, offset: Annotated[int, Query(ge=0)] = 0,
                  limit: Annotated[int, Query(ge=1, le=1000)] = 100,
                  columns: Annotated[list[str] | None, Query()] = None) -> m.UnitPage:
        """A page of the unit table (id, group, length, anchor, the unit fields)."""
        entry = registry.get_dataset(dataset_id)
        try:
            return convert.unit_page(entry.exploration[0], offset, limit, columns)
        except KeyError as exc:
            raise RequestInvalid(str(exc.args[0])) from None

    @router.post("/datasets/{dataset_id}/features/preview", response_model=m.FeaturesPreview,
                 responses=_errors(404, 422))
    def preview_features(dataset_id: str, body: m.PreviewFeatures) -> m.FeaturesPreview:
        """The features a selection builds: per feature its source, kind, columns, allowed
        roles, missing units and whether it is constant; the catalog, the exclusions and the
        warnings. Nothing in it depends on outcomes."""
        entry = registry.get_dataset(dataset_id)
        build, _ = build_of(entry, body.features)
        return convert.features_preview(entry.manifest, build)

    @router.post("/datasets/{dataset_id}/step-discovery", status_code=202,
                 response_model=m.JobRef, responses=_errors(404, 409, 422))
    def step_discovery(dataset_id: str, body: m.StepDiscoveryRequest) -> m.JobRef:
        """Start finding step patterns on a workflow_runs dataset; the job's result names the
        learned set it writes ({learned_set}: scorer workflow_strand, DROP by case). Name the
        set in a run's features to test them."""
        entry = registry.get_dataset(dataset_id)
        if entry.manifest.adapter != stepdiscovery.workflow.ADAPTER.name:
            raise RequestInvalid(f"step discovery takes a {stepdiscovery.workflow.ADAPTER.name} "
                                 f"dataset, not {entry.manifest.adapter}")
        spec = stepdiscovery.StepDiscoverySpec(share=body.share, seed=body.seed,
                                               max_patterns=body.max_patterns,
                                               min_support=body.min_support)
        return m.JobRef(job_id=runtime.dataset_jobs.step_discovery(entry, spec),
                        kind="step_discovery")

    # --- Runs ----------------------------------------------------------------------------------

    @router.post("/runs", status_code=202, response_model=m.Run, responses=_errors(404, 422))
    def create_run(body: m.CreateRun) -> m.Run:
        entry = registry.get_dataset(body.dataset)
        build, hit = build_of(entry, body.features)
        analysis, built = build_specs(entry, body.settings, build)
        dto = m.Run(id=registry.new_id("run_"), dataset=body.dataset, status="QUEUED",
                    settings=export.jsonable(analysis),
                    spec_ids=[specs.spec_id(s) for s in built],
                    progress=m.Progress(specs_total=len(built),
                                        tasks_total=sum(convert.n_tasks(s) for s in built)),
                    created_at=now(), features=convert.features_used(build))
        own = build is entry.build
        registry.add_run(RunEntry(dto=dto, dataset=entry, specs=tuple(built),
                                  build=None if own else build, build_hit=None if own else hit))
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


# --- Snapshots, sources and pulls (docs/STORAGE.md) ---------------------------------------------

def _storage_router(config: ServiceConfig, runtime: Runtime) -> APIRouter:
    router = APIRouter(responses=_errors(500))

    # --- Snapshots -----------------------------------------------------------------------------

    @router.post("/snapshots", status_code=201, response_model=m.Snapshot,
                 responses=_errors(422))
    def create_snapshot(body: m.CreateSnapshot | None = None) -> m.Snapshot:
        """A PENDING upload; it expires unless committed within staging_ttl_hours."""
        label = None if body is None else body.label
        return convert.snapshot(runtime.snapshots.create_upload(label))

    @router.get("/snapshots", response_model=list[m.Snapshot], responses=_errors(422))
    def list_snapshots(status: m.SnapshotStatus | None = None,
                       origin: m.SnapshotOrigin | None = None,
                       source_id: str | None = None) -> list[m.Snapshot]:
        """Newest first."""
        return [convert.snapshot(s) for s in runtime.snapshots.store.list(status, origin,
                                                                          source_id)]

    @router.get("/snapshots/{snapshot_id}", response_model=m.Snapshot,
                responses=_errors(404, 422))
    def get_snapshot(snapshot_id: str) -> m.Snapshot:
        return convert.snapshot(runtime.snapshots.store.get(snapshot_id))

    @router.delete("/snapshots/{snapshot_id}", status_code=204, response_class=Response,
                   responses=_errors(404, 409, 422))
    def delete_snapshot(snapshot_id: str) -> Response:
        """409 while a commit or pull writes it, or while a dataset, a registration or an
        active pull uses it. Its bytes go at the next collection."""
        runtime.snapshots.delete(snapshot_id)
        return Response(status_code=204)

    @router.post("/snapshots/{snapshot_id}/commit", response_model=m.Snapshot,
                 responses=_errors(404, 409, 422))
    def commit_snapshot(snapshot_id: str) -> m.Snapshot:
        """COMMITTED, or 422 with the manifest's problems (the snapshot stays PENDING)."""
        return runtime.snapshots.commit(snapshot_id)

    @router.get("/snapshots/{snapshot_id}/files", response_model=list[m.SnapshotFile],
                responses=_errors(404, 422))
    def list_snapshot_files(snapshot_id: str) -> list[m.SnapshotFile]:
        """The staged files while PENDING, the stored files once COMMITTED."""
        store = runtime.snapshots.store
        snap = store.get(snapshot_id)
        staged = {} if snap.status == "COMMITTED" else store.staged_files(snapshot_id)
        return convert.snapshot_files(snap, staged)

    @router.put("/snapshots/{snapshot_id}/files/{relpath:path}", response_model=m.SnapshotFile,
                responses=_errors(404, 409, 413, 422), openapi_extra=FILE_BODY)
    async def put_snapshot_file(snapshot_id: str, relpath: str,
                                request: Request) -> m.SnapshotFile:
        """Stage the body as the file `relpath` of a PENDING upload, replacing a staged file of
        that relpath. The body is streamed to disk; a Content-Length over max_file_mb is
        refused before reading."""
        snapshots = runtime.snapshots
        length = request.headers.get("content-length", "")
        if length.isdigit() and int(length) > config.max_file_bytes:
            raise TooLarge(config.max_file_bytes, f"the file {relpath!r}")
        (rel,) = check_relpaths([relpath])
        await anyio.to_thread.run_sync(snapshots.store.writable, snapshot_id)
        spool = await anyio.to_thread.run_sync(snapshots.spool, rel)
        try:
            async for chunk in request.stream():
                if chunk:
                    await anyio.to_thread.run_sync(spool.write, chunk)
            path = await anyio.to_thread.run_sync(spool.finish)
        except BaseException:
            spool.discard()
            raise
        return await anyio.to_thread.run_sync(snapshots.stage, snapshot_id, rel, path)

    @router.delete("/snapshots/{snapshot_id}/files/{relpath:path}", status_code=204,
                   response_class=Response, responses=_errors(404, 409, 422))
    def delete_snapshot_file(snapshot_id: str, relpath: str) -> Response:
        """Remove a staged file of a PENDING upload."""
        runtime.snapshots.store.remove_staged(snapshot_id, relpath)
        return Response(status_code=204)

    @router.get("/snapshots/{snapshot_id}/files/{relpath:path}", response_class=Response,
                responses={200: FILE_RESPONSE, **_errors(404, 409, 422)})
    def get_snapshot_file(snapshot_id: str, relpath: str) -> StreamingResponse:
        """A file of a COMMITTED snapshot."""
        fh, entry = runtime.snapshots.store.open_file(snapshot_id, relpath)
        return StreamingResponse(_read(fh), media_type="application/octet-stream", headers={
            "ETag": f'"{entry["digest"]}"', "Content-Length": str(entry["size"]),
            "Content-Disposition": _attachment(relpath)})

    # --- Sources -------------------------------------------------------------------------------

    @router.post("/sources", status_code=201, response_model=m.Source,
                 responses=_errors(409, 422, 503))
    def create_source(body: m.CreateSource) -> m.Source:
        """A saved API connection. The secret is write-only: responses show `has_secret`."""
        return runtime.pulls.create_source(body)

    @router.get("/sources", response_model=list[m.Source])
    def list_sources() -> list[m.Source]:
        """By name."""
        return runtime.pulls.list_sources()

    @router.get("/sources/{source_id}", response_model=m.Source, responses=_errors(404, 422))
    def get_source(source_id: str) -> m.Source:
        return runtime.pulls.get_source(source_id)

    @router.patch("/sources/{source_id}", response_model=m.Source,
                  responses=_errors(404, 409, 422, 503))
    def update_source(source_id: str, body: m.PatchSource) -> m.Source:
        """Change any of the create fields (`"secret": null` removes the secret); 409 while a
        pull is active."""
        return runtime.pulls.update_source(source_id, body)

    @router.delete("/sources/{source_id}", status_code=204, response_class=Response,
                   responses=_errors(404, 409, 422))
    def delete_source(source_id: str) -> Response:
        """Delete the source and its pulls; its snapshots stay, without a source. 409 while a
        pull is active."""
        runtime.pulls.delete_source(source_id)
        return Response(status_code=204)

    # --- Pulls ---------------------------------------------------------------------------------

    @router.post("/sources/{source_id}/pulls", status_code=202, response_model=m.Pull,
                 responses=_errors(404, 409, 422))
    def start_pull(source_id: str, body: m.StartPull | None = None) -> m.Pull:
        """Queue a pull of the source (409 PULL_ACTIVE, LINEAGE_CHANGED)."""
        return runtime.pulls.start(source_id, False if body is None else body.new_lineage)

    @router.get("/sources/{source_id}/pulls", response_model=list[m.Pull],
                responses=_errors(404, 422))
    def list_pulls(source_id: str) -> list[m.Pull]:
        """Newest first."""
        return runtime.pulls.list_pulls(source_id)

    @router.get("/pulls/{pull_id}", response_model=m.Pull, responses=_errors(404, 422))
    def get_pull(pull_id: str) -> m.Pull:
        return runtime.pulls.get_pull(pull_id)

    @router.get("/pulls/{pull_id}/events", response_class=StreamingResponse,
                responses={200: PULL_SSE_RESPONSE, **_errors(404, 422)})
    def pull_events(pull_id: str,
                    last_event_id: Annotated[int | None, Header()] = None,
                    after: Annotated[int | None, Query(ge=0)] = None) -> StreamingResponse:
        return _event_stream(runtime.pulls.pull_events(pull_id), last_event_id, after)

    return router


# --- Adapter builder (docs/ADAPTER_BUILDER_SPEC_CHANGES.md) --------------------------------------

def _builder_router(config: ServiceConfig, registry: Registry, runtime: Runtime,
                    limits: WorkerLimits) -> APIRouter:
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
        if _size(upload) > config.max_snapshot_bytes:
            raise UploadTooLarge(f"the upload has more than {config.max_snapshot_bytes} bytes")
        return upload.file.read()

    # --- Drafts --------------------------------------------------------------------------------

    @router.post("/adapter-drafts", status_code=201, response_model=m.DraftInfo,
                 responses=_errors(409, 422))
    def create_draft(body: m.CreateDraft) -> m.DraftInfo:
        base_ref = None if body.base is None else (body.base.name, body.base.version)
        return draft_info(runtime.drafts.create(body.name, body.version, base_ref,
                                        store=base.repository()))

    @router.get("/adapter-drafts", response_model=list[m.DraftInfo])
    def list_drafts() -> list[m.DraftInfo]:
        return [draft_info(d) for d in runtime.drafts.list()]

    @router.get("/adapter-drafts/{draft_id}", response_model=m.DraftInfo,
                responses=_errors(404, 422))
    def get_draft(draft_id: str) -> m.DraftInfo:
        return draft_info(runtime.drafts.get(draft_id))

    @router.patch("/adapter-drafts/{draft_id}", response_model=m.DraftInfo,
                  responses=_errors(404, 409, 422))
    def rename_draft(draft_id: str, body: m.RenameDraft) -> m.DraftInfo:
        return draft_info(runtime.drafts.rename(draft_id, body.name, body.version,
                                        store=base.repository()))

    @router.delete("/adapter-drafts/{draft_id}", status_code=204, response_class=Response,
                   responses=_errors(404, 409, 422))
    def delete_draft(draft_id: str) -> Response:
        with registry.lock:
            busy = registry.active_job(draft_id)
            if busy is not None:
                raise Conflict(f"draft {draft_id!r} has a running job {busy.id!r}")
            runtime.drafts.delete(draft_id)
        return Response(status_code=204)

    @router.get("/adapter-drafts/{draft_id}/files/{path:path}", response_model=m.FileContent,
                responses=_errors(404, 422))
    def get_draft_file(draft_id: str, path: str) -> m.FileContent:
        return m.FileContent(path=path, text=runtime.drafts.read_file(draft_id, path))

    @router.put("/adapter-drafts/{draft_id}/files/{path:path}", response_model=m.DraftInfo,
                responses=_errors(404, 409, 413, 422))
    def put_draft_file(draft_id: str, path: str, body: m.WriteFile) -> m.DraftInfo:
        size = len(body.text.encode("utf-8"))
        if size > MAX_SPEC_BYTES:
            raise UploadTooLarge(f"the file has {size} bytes; adapter.yaml and logic/ may hold "
                                 f"{MAX_SPEC_BYTES}")
        return draft_info(runtime.drafts.write_file(draft_id, path, body.text))

    @router.delete("/adapter-drafts/{draft_id}/files/{path:path}", response_model=m.DraftInfo,
                   responses=_errors(404, 409, 422))
    def delete_draft_file(draft_id: str, path: str) -> m.DraftInfo:
        return draft_info(runtime.drafts.delete_file(draft_id, path))

    @router.post("/adapter-drafts/{draft_id}/fixture", response_model=m.DraftInfo,
                 responses=_errors(404, 413, 422))
    def upload_fixture(draft_id: str,
                       files: Annotated[list[UploadFile], File()]) -> m.DraftInfo:
        runtime.drafts.path(draft_id)
        paths = upload_paths([f.filename for f in files])
        total = sum(_size(f) for f in files)
        if total > config.max_snapshot_bytes:
            raise UploadTooLarge(f"the upload has {total} bytes; the limit is "
                                 f"{config.max_snapshot_bytes}")
        return draft_info(runtime.drafts.replace_fixture(
            draft_id, [(rel, f.file.read()) for f, rel in zip(files, paths, strict=True)]))

    @router.post("/adapter-drafts/{draft_id}/validate", status_code=202, response_model=m.JobRef,
                 responses=_errors(404, 409, 422))
    def validate_draft(draft_id: str) -> m.JobRef:
        return m.JobRef(job_id=runtime.builder.validate(draft_id), kind="validate")

    @router.get("/adapter-drafts/{draft_id}/validation", response_model=m.ValidationReport,
                responses=_errors(404, 409, 422))
    def get_validation(draft_id: str) -> m.ValidationReport:
        found = runtime.drafts.validation(draft_id)
        if found is None:
            raise Conflict(f"draft {draft_id!r} has never been validated")
        return m.ValidationReport(**found["report"])

    @router.post("/adapter-drafts/{draft_id}/preview", response_model=m.FeaturePreview,
                 responses=_errors(404, 422))
    def preview_feature(draft_id: str, body: m.PreviewRequest) -> m.FeaturePreview:
        draft = runtime.drafts.get(draft_id)
        return convert.feature_preview(run_isolated(
            "preview", {"draft_dir": runtime.drafts.path(draft.id), "feature": body.feature,
                        "n_units": body.n_units, "home": runtime.drafts.home}, limits))

    @router.post("/adapter-drafts/{draft_id}/publish", status_code=201,
                 response_model=m.StoredAdapterInfo, responses=_errors(404, 409, 422))
    def publish_draft(draft_id: str) -> m.StoredAdapterInfo:
        ref = publish.publish_draft(runtime.drafts, draft_id, runtime.drafts.home)
        return stored_info(ref.name, ref.version)

    # --- Discovery runs on datasets (separation spec 6.4, 9.1) ---------------------------------

    testing = config.discovery_test_modules

    @router.get("/discovery/modules", response_model=list[m.DiscoveryModuleInfo])
    def list_discovery_modules() -> list[m.DiscoveryModuleInfo]:
        return [convert.discovery_module_info(module)
                for module in discovery_modules.modules(testing=testing).values()]

    @router.post("/discovery/runs", status_code=202, response_model=m.JobRef,
                 responses=_errors(404, 409, 422))
    def start_discovery(body: m.DiscoveryRequest) -> m.JobRef:
        """Start a discovery run on a registered dataset; the request is checked first
        (PARAMS_INVALID, ...). The job's result names the run ({run_id, reused})."""
        entry = registry.get_dataset(body.dataset)
        if body.scheme.type == "insample":
            raise DiscoveryError("SCHEME_NOT_ALLOWED", [
                "scheme.type: insample is for the calibration suite only"])
        module = discovery_modules.get_discovery_module(body.module, testing=testing)
        request = convert.discovery_request(body)
        discovery_runs.check_request(module, request, base.for_manifest(entry.manifest))
        return m.JobRef(job_id=runtime.dataset_jobs.discover(entry, body.module, request,
                                                             testing), kind="discover")

    @router.get("/discovery/runs", response_model=list[m.RunSummary], responses=_errors(404, 422))
    def list_discovery_runs(dataset: str | None = None) -> list[m.RunSummary]:
        """Every discovery run, newest first; of the registered dataset `dataset` (runs on
        the same manifest) if given."""
        fingerprint = None
        if dataset is not None:
            fingerprint = registry.get_dataset(dataset).manifest.fingerprint
        return [convert.run_summary(r) for r in discovery_runs.list_runs(
            fingerprint=fingerprint)]

    @router.get("/discovery/runs/{run_id}", response_model=m.RunDetail,
                responses=_errors(404, 422))
    def get_discovery_run(run_id: str, name_prefix: str = "disc_") -> m.RunDetail:
        return convert.run_detail(discovery_runs.run_detail(run_id, name_prefix))

    @router.post("/discovery/runs/{run_id}/learned-sets", status_code=201,
                 response_model=m.LearnedSetInfo, responses=_errors(404, 422))
    def create_learned_set(run_id: str, body: m.CreateLearnedSet) -> m.LearnedSetInfo:
        """A learned set of the selected candidates of a run (scorer sequence, exclusion
        MASK); name it in a run's features to test them. The same selection gives the same
        set."""
        return convert.learned_set_info(discovery_runs.create_learned_set(
            run_id, convert.selection(body.selection), body.name_prefix))

    @router.get("/jobs/{job_id}", response_model=m.Job, responses=_errors(404, 422))
    def get_job(job_id: str) -> m.Job:
        job = registry.get_job(job_id)
        with registry.lock:
            return m.Job(id=job.id, kind=job.kind, subject=job.subject, status=job.status,
                         result=job.result, problem=job.problem)

    @router.get("/jobs/{job_id}/events", response_class=StreamingResponse,
                responses={200: SSE_RESPONSE, **_errors(404, 422)})
    def job_events(job_id: str,
                   last_event_id: Annotated[int | None, Header()] = None,
                   after: Annotated[int | None, Query(ge=0)] = None) -> StreamingResponse:
        return _event_stream(registry.get_job(job_id).events, last_event_id, after)

    # --- Feature spec drafts (separation spec 8.2, 9.1) ----------------------------------------

    def fdraft_info(d: Draft) -> m.FeatureSpecDraftInfo:
        job = registry.active_job(d.id)
        return convert.featurespec_draft_info(d, None if job is None else m.JobRef(
            job_id=job.id, kind=job.kind))

    def stored_spec(name: str, version: str) -> m.FeatureSpecInfo:
        spec = feature_load.open_spec(name, version)
        return convert.feature_spec_info(
            spec, False, feature_load.repository().ref(name, version).published_at)

    @router.post("/feature-spec-drafts", status_code=201, response_model=m.FeatureSpecDraftInfo,
                 responses=_errors(404, 409, 422))
    def create_feature_spec_draft(body: m.CreateFeatureSpecDraft) -> m.FeatureSpecDraftInfo:
        """A new feature spec draft: a copy of a published feature spec (`base`), or the
        template for an adapter version (`adapter`)."""
        return fdraft_info(runtime.feature_drafts.create(
            body.name, body.version,
            None if body.base is None else (body.base.name, body.base.version),
            store=feature_load.repository(),
            adapter=None if body.adapter is None else (body.adapter.name, body.adapter.version)))

    @router.get("/feature-spec-drafts", response_model=list[m.FeatureSpecDraftInfo])
    def list_feature_spec_drafts() -> list[m.FeatureSpecDraftInfo]:
        return [fdraft_info(d) for d in runtime.feature_drafts.list()]

    @router.get("/feature-spec-drafts/{draft_id}", response_model=m.FeatureSpecDraftInfo,
                responses=_errors(404, 422))
    def get_feature_spec_draft(draft_id: str) -> m.FeatureSpecDraftInfo:
        return fdraft_info(runtime.feature_drafts.get(draft_id))

    @router.patch("/feature-spec-drafts/{draft_id}", response_model=m.FeatureSpecDraftInfo,
                  responses=_errors(404, 409, 422))
    def rename_feature_spec_draft(draft_id: str,
                                  body: m.RenameDraft) -> m.FeatureSpecDraftInfo:
        return fdraft_info(runtime.feature_drafts.rename(draft_id, body.name, body.version,
                                                         store=feature_load.repository()))

    @router.delete("/feature-spec-drafts/{draft_id}", status_code=204, response_class=Response,
                   responses=_errors(404, 409, 422))
    def delete_feature_spec_draft(draft_id: str) -> Response:
        with registry.lock:
            busy = registry.active_job(draft_id)
            if busy is not None:
                raise Conflict(f"draft {draft_id!r} has a running job {busy.id!r}")
            runtime.feature_drafts.delete(draft_id)
        return Response(status_code=204)

    @router.get("/feature-spec-drafts/{draft_id}/files/{path:path}",
                response_model=m.FileContent, responses=_errors(404, 422))
    def get_feature_spec_draft_file(draft_id: str, path: str) -> m.FileContent:
        return m.FileContent(path=path, text=runtime.feature_drafts.read_file(draft_id, path))

    @router.put("/feature-spec-drafts/{draft_id}/files/{path:path}",
                response_model=m.FeatureSpecDraftInfo, responses=_errors(404, 409, 413, 422))
    def put_feature_spec_draft_file(draft_id: str, path: str,
                                    body: m.WriteFile) -> m.FeatureSpecDraftInfo:
        size = len(body.text.encode("utf-8"))
        if size > MAX_SPEC_BYTES:
            raise UploadTooLarge(f"the file has {size} bytes; featurespec.yaml, fixture.json "
                                 f"and logic/ may hold {MAX_SPEC_BYTES}")
        return fdraft_info(runtime.feature_drafts.write_file(draft_id, path, body.text))

    @router.delete("/feature-spec-drafts/{draft_id}/files/{path:path}",
                   response_model=m.FeatureSpecDraftInfo, responses=_errors(404, 409, 422))
    def delete_feature_spec_draft_file(draft_id: str, path: str) -> m.FeatureSpecDraftInfo:
        return fdraft_info(runtime.feature_drafts.delete_file(draft_id, path))

    @router.post("/feature-spec-drafts/{draft_id}/validate", status_code=202,
                 response_model=m.JobRef, responses=_errors(404, 409, 422))
    def validate_feature_spec_draft(draft_id: str) -> m.JobRef:
        """Validate the draft on its adapter's fixture: spec (V-04 against the adapter), logic,
        build, conformance (CF-06)."""
        return m.JobRef(job_id=runtime.feature_builder.validate(draft_id), kind="validate")

    @router.get("/feature-spec-drafts/{draft_id}/validation", response_model=m.ValidationReport,
                responses=_errors(404, 409, 422))
    def get_feature_spec_validation(draft_id: str) -> m.ValidationReport:
        found = runtime.feature_drafts.validation(draft_id)
        if found is None:
            raise Conflict(f"draft {draft_id!r} has never been validated")
        return m.ValidationReport(**found["report"])

    @router.post("/feature-spec-drafts/{draft_id}/preview", response_model=m.FeaturePreview,
                 responses=_errors(404, 422))
    def preview_feature_spec_feature(draft_id: str, body: m.PreviewRequest) -> m.FeaturePreview:
        draft = runtime.feature_drafts.get(draft_id)
        return convert.feature_preview(run_isolated(
            "preview_features", {**homes(), "draft_dir": runtime.feature_drafts.path(draft.id),
                                 "feature": body.feature, "n_units": body.n_units}, limits))

    @router.post("/feature-spec-drafts/{draft_id}/publish", status_code=201,
                 response_model=m.FeatureSpecInfo, responses=_errors(404, 409, 422))
    def publish_feature_spec_draft(draft_id: str) -> m.FeatureSpecInfo:
        ref = feature_build.publish_draft(runtime.feature_drafts, draft_id,
                                          runtime.feature_drafts.home)
        return stored_spec(ref.name, ref.version)

    # --- Stored feature specs ------------------------------------------------------------------

    @router.get("/feature-specs/{name}/versions", response_model=list[m.FeatureSpecInfo],
                responses=_errors(404, 422))
    def list_feature_spec_versions(name: str) -> list[m.FeatureSpecInfo]:
        """Every published version of a stored feature spec."""
        refs = feature_load.repository().versions(name)
        if not refs:
            raise NotFound(f"no stored feature spec {name!r}")
        return [stored_spec(r.name, r.version) for r in refs]

    @router.get("/feature-specs/{name}/{version}/export", response_class=Response,
                responses={200: {"description": "The published directory as a zip",
                                 "content": {"application/zip": {"schema": {
                                     "type": "string", "format": "binary"}}}},
                           **_errors(404, 422)})
    def export_feature_spec(name: str, version: str) -> Response:
        data = feature_build.export_zip(runtime.feature_drafts.home, name, version)
        return Response(data, media_type="application/zip", headers={
            "Content-Disposition": f'attachment; filename="{name}-{version}.zip"'})

    @router.post("/feature-specs/import", status_code=201, response_model=m.FeatureSpecDraftInfo,
                 responses=_errors(413, 422))
    def import_feature_spec(file: Annotated[UploadFile, File()]) -> m.FeatureSpecDraftInfo:
        return fdraft_info(feature_build.import_zip(read_upload(file), runtime.feature_drafts))

    @router.delete("/feature-specs/{name}/{version}", status_code=204, response_class=Response,
                   responses=_errors(404, 409, 422))
    def delete_feature_spec(name: str, version: str) -> Response:
        """Remove a published version; refused while a registered dataset or a run of one
        uses it."""
        feature_load.repository().ref(name, version)
        with registry.lock:
            used = registry.feature_spec_users(name, version)
            if used:
                raise Conflict(f"{name} {version} is used by registered datasets and runs: "
                               + ", ".join(used))
            feature_build.delete(runtime.feature_drafts.home, name, version)
        return Response(status_code=204)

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
        data = publish.export_zip(runtime.drafts.home, name, version)
        return Response(data, media_type="application/zip", headers={
            "Content-Disposition": f'attachment; filename="{name}-{version}.zip"'})

    @router.post("/adapters/import", status_code=201, response_model=m.DraftInfo,
                 responses=_errors(413, 422))
    def import_adapter(file: Annotated[UploadFile, File()]) -> m.DraftInfo:
        return draft_info(publish.import_zip(read_upload(file), runtime.drafts))

    @router.delete("/adapters/{name}/{version}", status_code=204, response_class=Response,
                   responses=_errors(404, 409, 422))
    def delete_adapter(name: str, version: str) -> Response:
        stored_version(name, version)
        with registry.lock:             # no dataset can register meanwhile with this version
            used = registry.datasets_using(name, version)
            if used:
                raise Conflict(f"{name} {version} is used by registered datasets: "
                               + ", ".join(used))
            publish.delete(runtime.drafts.home, name, version)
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

