"""Layer 1: data and core objects -> the API's models.

Pure functions. Values are taken from the public data and core functions that produce them
(`data.qc.tables`, `data.export.spec_record`, `data.specs.merge_settings`, ...), never recomputed.
"""
from __future__ import annotations

import math
import typing
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel

from core import planner
from core.types import (AnalysisSpec, InvalidDataset, InvalidPlan, InvalidSpec, ResultSet,
                        TaskOutcome)
from data import export, plans, qc, specs
from data.adapters.base import Adapter
from data.adapters.build import discover
from data.adapters.build.drafts import Draft
from data.adapters.build.preview import FeaturePreviewResult
from data.adapters.build.validate import AdapterWarning, ValidationResult
from data.adapters.utils.definition import LOGIC_DIR
from data.adapters.utils.discovery import (DISCOVERY_CODES, BudgetExceeded, DiscoveryError,
                                           DiscoveryModule)
from data.adapters.utils.errors import (AdapterExists, DefinitionModified, DraftNotFound,
                                        DraftNotValidated, SpecError, StarlarkError)
from data.contracts import (BuildResult, ContractViolation, HypothesisDef, Manifest,
                            ManifestError, QCReport, ReaderError, UnknownAdapter)
from data.discovery.registry import DiscoveryModuleUnknown
from sources.errors import SourceError
from storage import pulls as stored_pulls
from storage import snapshots as stored_snapshots
from storage.errors import (BlobCorrupted, BlobMissing, LineageChanged, NameTaken, NotFound,
                            PullActive, RelpathError, SnapshotInUse, SnapshotInvalid,
                            SnapshotNotCommitted, StatusConflict, TooLarge)

from . import models as m
from .errors import ApiError, ProblemError

# Exception -> (HTTP status, Problem.code, title); the first matching class wins (a
# StarlarkError's code is STARLARK_ + its kind).
DOMAIN_ERRORS: tuple[tuple[type[Exception], int, str, str], ...] = (
    (DefinitionModified, 500, "DEFINITION_MODIFIED", "Stored adapter modified after publish"),
    (SpecError, 422, "SPEC_INVALID", "Invalid adapter definition"),
    (StarlarkError, 422, "STARLARK_", "Starlark logic failed"),
    (AdapterExists, 409, "ADAPTER_EXISTS", "Adapter exists"),
    (DraftNotValidated, 409, "DRAFT_NOT_VALIDATED", "Draft not validated"),
    (DraftNotFound, 404, "NOT_FOUND", "Not found"),
    (ManifestError, 422, "MANIFEST_INVALID", "Invalid manifest"),
    (ReaderError, 422, "READER_ERROR", "Unreadable input file"),
    (ContractViolation, 422, "CONTRACT_VIOLATION", "Input contract violated"),
    (UnknownAdapter, 422, "UNKNOWN_ADAPTER", "Unknown adapter"),
    (InvalidDataset, 422, "INVALID_DATASET", "Invalid dataset"),
    (InvalidSpec, 422, "INVALID_SPEC", "Invalid analysis spec"),
    (InvalidPlan, 422, "PLAN_INVALID", "Invalid plan"),
    (DiscoveryModuleUnknown, 404, "DISCOVERY_MODULE_UNKNOWN", "Unknown discovery module"),
    (BudgetExceeded, 422, "DISCOVERY_BUDGET_EXCEEDED", "Discovery budget exceeded"),
    # storage (docs/STORAGE.md); the subclasses of StatusConflict before it
    (RelpathError, 422, "UPLOAD_INVALID", "Invalid upload"),
    (SnapshotInvalid, 422, "UPLOAD_INVALID", "Invalid upload"),
    (TooLarge, 413, "UPLOAD_TOO_LARGE", "Upload too large"),
    (NotFound, 404, "NOT_FOUND", "Not found"),
    (SnapshotNotCommitted, 409, "SNAPSHOT_NOT_COMMITTED", "Snapshot not committed"),
    (SnapshotInUse, 409, "SNAPSHOT_IN_USE", "Snapshot in use"),
    (PullActive, 409, "PULL_ACTIVE", "Pull active"),
    (LineageChanged, 409, "LINEAGE_CHANGED", "Lineage changed"),
    (NameTaken, 409, "CONFLICT", "Conflict"),
    (StatusConflict, 409, "CONFLICT", "Conflict"),
    (BlobCorrupted, 500, "BLOB_CORRUPTED", "Stored file corrupted"),
    (BlobMissing, 500, "BLOB_MISSING", "Stored file missing"),
)
# A SourceError's HTTP status and title by its code: the Problem stored in a failed pull.
SOURCE_ERRORS: dict[str, tuple[int, str]] = {
    "UPSTREAM_ERROR": (502, "Upstream error"), "EGRESS_REFUSED": (422, "Egress refused"),
    "PULL_TIMEOUT": (504, "Pull timed out"), "PULL_LIMIT": (422, "Pull limit reached"),
    "PULL_TOO_LARGE": (413, "Pull too large"), "PULL_FORMAT": (422, "Unexpected response")}
# The domain errors whose `problems` are their `.problems`.
_LISTED = (ManifestError, ContractViolation, SpecError, RelpathError, SnapshotInvalid)
# A DiscoveryError's HTTP status by its code (discovery spec 9.3); 422 for the others.
DISCOVERY_STATUS: dict[str, int] = {
    "DISCOVERY_DATA_MISSING": 409, "DATA_STAGES_INVALID": 409, "RUN_STALE": 409,
    "FILE_OWNED_BY_DISCOVERY": 409, "RUN_NOT_FOUND": 404, "PAYLOAD_TOO_LARGE": 413,
    "DISCOVERY_MODULE_FAILED": 500}
PARAM_TYPES: tuple[tuple[type, str], ...] = (   # bool before int: a bool is an int
    (bool, "bool"), (int, "int"), (float, "float"), (str, "str"), (list, "list"), (tuple, "list"))
SCALAR_SETTING_TYPES: dict[Any, str] = {int: "int", float: "float", str: "str"}


def real(x: float | None) -> float | str | None:
    """A finite float unchanged; inf, -inf, nan as "Infinity", "-Infinity", "NaN"."""
    if x is None:
        return None
    x = float(x)
    if math.isnan(x):
        return "NaN"
    if math.isinf(x):
        return "Infinity" if x > 0 else "-Infinity"
    return x


# --- Errors ------------------------------------------------------------------------------------

def problem(exc: BaseException) -> m.Problem:
    """The Problem of an exception: a ProblemError's problem unchanged, an ApiError as it
    declares, a data, core or storage error by DOMAIN_ERRORS, a pull's error by its code,
    anything else 500 INTERNAL with the exception's type and message."""
    if isinstance(exc, ProblemError):
        return exc.problem
    if isinstance(exc, ApiError):
        return m.Problem(title=exc.title, status=exc.status, code=exc.code,
                         detail=exc.detail, problems=list(exc.problems))
    if isinstance(exc, DiscoveryError):
        return m.Problem(title=DISCOVERY_CODES[exc.code].capitalize(),
                         status=DISCOVERY_STATUS.get(exc.code, 422), code=exc.code,
                         detail=str(exc), problems=list(exc.problems))
    if isinstance(exc, SourceError):
        status, title = SOURCE_ERRORS[exc.code]
        return m.Problem(title=title, status=status, code=exc.code, detail=str(exc))
    for cls, status, code, title in DOMAIN_ERRORS:
        if isinstance(exc, cls):
            if isinstance(exc, _LISTED):
                problems = list(exc.problems)
            elif isinstance(exc, InvalidDataset | InvalidPlan):
                problems = list(exc.violations)
            else:
                problems = [str(exc)]
            location = None
            if isinstance(exc, StarlarkError):
                code += exc.kind
                if exc.file is not None:
                    location = m.SourceLocation(path=f"{LOGIC_DIR}/{exc.file}", line=exc.line,
                                                column=exc.col)
            return m.Problem(title=title, status=status, code=code, detail=str(exc),
                             problems=problems, location=location)
    return m.Problem(title="Internal error", status=500, code="INTERNAL",
                     detail=f"{type(exc).__name__}: {exc}")


# --- Adapters ----------------------------------------------------------------------------------

class _Everything:
    """A container holding every name: passed as `available` to an adapter's catalog, it lists
    every entry the adapter can offer."""

    def __contains__(self, name: object) -> bool:
        return True


def _param_type(name: str, value: Any) -> str:
    for cls, label in PARAM_TYPES:
        if isinstance(value, cls):
            return label
    raise TypeError(f"adapter parameter {name!r} has a default of unsupported type "
                    f"{type(value).__name__}")


def _setting_type(annotation: Any) -> str:
    """The SettingInfo type of an AnalysisSettings field annotation."""
    args = typing.get_args(annotation)
    if type(None) in args:
        (inner,) = (a for a in args if a is not type(None))
        return f"{_setting_type(inner)}|null"
    if typing.get_origin(annotation) is list:
        return "list"
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return "object"
    return SCALAR_SETTING_TYPES[annotation]


def hypothesis_info(h: HypothesisDef) -> m.HypothesisInfo:
    return m.HypothesisInfo(name=h.name, components=list(h.components), stratum=h.stratum,
                            extra_baseline=list(h.extra_baseline), description=h.description)


def stored_adapter_info(adapter: Adapter, published_at: str | None = None) -> m.StoredAdapterInfo:
    """Params in definition order; the whole catalog; every settable AnalysisSpec field with
    its default after merging the core's and the adapter's defaults; kind, and for a stored
    adapter its definition_hash, description, unit, positions and published_at."""
    params = [m.ParamInfo(name=k, type=_param_type(k, v),
                          default=export.jsonable(v))
              for k, v in adapter.param_defaults.items()]
    catalog = adapter.catalog(dict(adapter.param_defaults), _Everything())
    defaults = specs.merge_settings(adapter.analysis_defaults, {})
    fields = m.AnalysisSettings.model_fields
    settings = [m.SettingInfo(name=k,
                              type=_setting_type(fields[k].annotation),
                              default=export.jsonable(v))
                for k, v in defaults.items() if k not in specs.DERIVED]
    stored = getattr(adapter, "kind", None) == "stored"
    spec = adapter.spec if stored else None
    return m.StoredAdapterInfo(
        name=adapter.name, version=adapter.version, params=params,
        catalog=[hypothesis_info(h) for h in catalog], settings=settings,
        kind="stored" if stored else "builtin",
        definition_hash=adapter.definition_hash if stored else None,
        description=spec.description if stored else None, unit=spec.unit if stored else None,
        positions=spec.positions if stored else None, published_at=published_at)


# --- Datasets and specs ------------------------------------------------------------------------

def _named(columns: Sequence[str], row: Sequence[Any]) -> dict[str, Any]:
    """A QC table row as {column: value}, without the leading `dataset` column."""
    return {c: v for c, v in zip(columns, row, strict=True) if c != "dataset"}


def qc_info(report: QCReport, dataset_id: str) -> m.QCInfo:
    tables = qc.tables(report, dataset_id)
    drops = [m.DropInfo(**_named(qc.UNITS_COLUMNS, r)) for r in tables["qc_units"]]
    reads = []
    for r in tables["qc_reads"]:
        row = _named(qc.READS_COLUMNS, r)
        row.update(median_reads=real(row["median_reads"]), mean_reads=real(row["mean_reads"]))
        reads.append(m.ReadsInfo(**row))
    return m.QCInfo(units_annotated=report.units_annotated, units_kept=report.units_kept,
                    drops=drops, reads=reads)


def dataset(id: str, snapshot: m.SnapshotRef, label: str | None, manifest: Manifest,
            build: BuildResult, created_at: str) -> m.Dataset:
    ds = build.dataset
    return m.Dataset(
        id=id, dataset_id=manifest.dataset_id,
        adapter=m.AdapterRef(name=build.adapter[0], version=build.adapter[1]),
        snapshot=snapshot, label=label,
        fingerprint=manifest.fingerprint, dataset_hash=ds.content_hash,
        n_units=len(ds.units), n_groups=len({u.group for u in ds.units}),
        replicates=[m.ReplicateInfo(id=r.id, kind=r.kind, parent=r.parent)
                    for r in ds.replicates],
        channels=list(ds.channels),
        hypotheses=[hypothesis_info(h) for h in build.catalog],
        manifest_analysis=export.jsonable(manifest.analysis),
        qc=qc_info(build.qc, manifest.dataset_id), warnings=dataset_warnings(manifest, build),
        created_at=created_at, n_runs=0, latest_run=None)   # the registry fills in the runs


def dataset_warnings(manifest: Manifest, build: BuildResult) -> list[m.Warning]:
    """ADAPTER_VERSION_NOT_PINNED for a stored adapter the manifest does not pin."""
    if build.dataset.provenance.get("adapter_kind") != "stored" or manifest.adapter_pinned:
        return []
    name, version = build.adapter
    return [m.Warning(code="ADAPTER_VERSION_NOT_PINNED", feature=None,
                      message=f"[dataset] sets no adapter_version; built with the latest "
                              f"version of {name}, {version}")]


def effective_settings(manifest: Manifest, settings: m.AnalysisSettings) -> dict[str, Any]:
    """The manifest's [analysis] table updated by the fields the request sets."""
    return {**manifest.analysis, **settings.model_dump(exclude_unset=True)}


def n_tasks(spec: AnalysisSpec) -> int:
    """Planner nodes of a spec: the global tasks plus the per-hypothesis tasks per hypothesis."""
    return len(planner.GLOBAL) + len(planner.PER_HYPOTHESIS) * len(spec.hypotheses)


def spec_info(spec: AnalysisSpec) -> m.SpecInfo:
    return m.SpecInfo(spec_id=specs.spec_id(spec), hypotheses=list(spec.hypotheses),
                      bundles={h: list(spec.components(h)) for h in spec.hypotheses},
                      baseline_covariates=list(spec.baseline_covariates), strata=spec.strata,
                      n_folds=spec.n_folds, n_tasks=n_tasks(spec),
                      spec=export.spec_record(spec))


# --- Snapshots, sources and pulls --------------------------------------------------------------

def timestamp(t: datetime | None) -> str | None:
    """A database time as `registry.now()` writes times: RFC 3339 UTC with microseconds."""
    if t is None:
        return None
    return t.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def stored_problem(error: Mapping[str, Any] | None) -> m.Problem | None:
    """The Problem a snapshot or pull row stores as its `error`."""
    return None if error is None else m.Problem.model_validate(dict(error))


def undeclared_warnings(undeclared: Sequence[str]) -> list[m.Warning]:
    if not undeclared:
        return []
    return [m.Warning(code="UNDECLARED_FILES", feature=None,
                      message=f"{len(undeclared)} file(s) the manifest does not name are kept "
                              f"in the snapshot but never read: {', '.join(undeclared)}")]


def snapshot_ref(s: stored_snapshots.Snapshot) -> m.SnapshotRef:
    return m.SnapshotRef(id=s.id, origin=s.origin, label=s.label)


def snapshot(s: stored_snapshots.Snapshot) -> m.Snapshot:
    """UNDECLARED_FILES is reported for uploads only: a pull writes what its connector
    produces, whether or not the template reads it."""
    return m.Snapshot(
        id=s.id, status=s.status, origin=s.origin, label=s.label,
        source=(None if s.source_id is None or s.source_name is None
                else m.SourceRef(id=s.source_id, name=s.source_name)),
        pull_id=s.pull_id, parent_id=s.parent_id, manifest_dataset=s.manifest_dataset,
        manifest_adapter=s.manifest_adapter, n_files=s.n_files, total_bytes=s.total_bytes,
        created_at=timestamp(s.created_at), committed_at=timestamp(s.committed_at),
        expires_at=timestamp(s.expires_at), error=stored_problem(s.error),
        warnings=undeclared_warnings(s.undeclared()) if s.origin == "UPLOAD" else [])


def snapshot_files(s: stored_snapshots.Snapshot,
                   staged: Mapping[str, int]) -> list[m.SnapshotFile]:
    """The stored files of a COMMITTED snapshot, else the staged files (relpath -> size)."""
    if s.status == "COMMITTED":
        return [m.SnapshotFile(relpath=rel, size=int(e["size"]), digest=str(e["digest"]),
                               declared=bool(e["declared"]))
                for rel, e in (s.files or {}).items()]
    return [m.SnapshotFile(relpath=rel, size=size, digest=None, declared=None)
            for rel, size in staged.items()]


def source(s: stored_pulls.Source) -> m.Source:
    """Never the secret: `has_secret` only."""
    return m.Source(id=s.id, name=s.name, connector=s.connector,
                    config=export.jsonable(dict(s.config)), has_secret=s.has_secret,
                    manifest_template=s.manifest_template, acquisition_hash=s.acquisition_hash,
                    created_at=timestamp(s.created_at), updated_at=timestamp(s.updated_at))


def pull(p: stored_pulls.Pull) -> m.Pull:
    return m.Pull(id=p.id, source_id=p.source_id, status=p.status, new_lineage=p.new_lineage,
                  parent_snapshot_id=p.parent_snapshot_id, snapshot_id=p.snapshot_id,
                  unchanged=p.unchanged, stats=None if p.stats is None else dict(p.stats),
                  error=stored_problem(p.error), created_at=timestamp(p.created_at),
                  started_at=timestamp(p.started_at), finished_at=timestamp(p.finished_at))


# --- Adapter builder ---------------------------------------------------------------------------

def warning(w: AdapterWarning) -> m.Warning:
    return m.Warning(code=w.code, message=w.message, feature=w.feature)


def spec_problems(problems: Sequence[str]) -> list[m.Problem]:
    """A draft's fast-check problems as one SPEC_INVALID Problem (none if there are none)."""
    if not problems:
        return []
    return [m.Problem(title="Invalid adapter definition", status=422, code="SPEC_INVALID",
                      detail=f"the draft has {len(problems)} problem(s)",
                      problems=list(problems))]


def draft_info(d: Draft, active_job: m.JobRef | None) -> m.DraftInfo:
    """The DraftInfo of a draft whose running job (if any) is `active_job`."""
    last = d.last_validation
    return m.DraftInfo(
        id=d.id, name=d.name, version=d.version,
        base=None if d.base is None else m.AdapterRef(name=d.base[0], version=d.base[1]),
        created_at=d.created_at, updated_at=d.updated_at,
        files=[m.FileInfo(path=p, size=n) for p, n in d.files], content_hash=d.content_hash,
        last_validation=None if last is None else m.ValidationSummary(**last),
        problems=spec_problems(d.problems),
        active_job=active_job,
        discovery_data=None if d.discovery_data is None else m.DiscoveryDataInfo(
            **d.discovery_data),
        discovery=None if d.discovery is None else m.AppliedDiscovery(**d.discovery))


def validation_report(r: ValidationResult) -> m.ValidationReport:
    dataset = None
    if r.dataset is not None:
        s = r.dataset
        dataset = m.DatasetSummary(
            n_units=s.n_units, n_positions=s.n_positions, replicates=list(s.replicates),
            channels=list(s.channels),
            features=[m.FeatureSummary(name=f.name, role=f.role, kind=f.kind,
                                       n_columns=f.n_columns, dropped=dict(f.dropped))
                      for f in s.features],
            catalog=[m.CatalogEntry(name=n, components=list(c)) for n, c in s.catalog],
            discovery_overlap=None if s.discovery_overlap is None else m.DiscoveryOverlap(
                **{**s.discovery_overlap, "fraction": real(s.discovery_overlap["fraction"])}))
    return m.ValidationReport(
        content_hash=r.content_hash, ok=r.ok, problems=[problem(e) for e in r.errors],
        warnings=[warning(w) for w in r.warnings],
        stages=[m.StageInfo(stage=s.stage, status=s.status, duration_ms=s.duration_ms)
                for s in r.stages],
        conformance=[m.CheckInfo(check=c.check, passed=c.passed, detail=c.detail)
                     for c in r.conformance],
        dataset=dataset, qc=None if r.qc is None else qc_info(r.qc, "fixture"))


def feature_preview(p: FeaturePreviewResult) -> m.FeaturePreview:
    d = p.distribution
    return m.FeaturePreview(
        feature=p.feature, role=p.role, kind=p.kind, n_columns=p.n_columns,
        units=[m.PreviewUnit(id=u.id, fields=export.jsonable(dict(u.fields)),
                             value=export.jsonable(u.value)) for u in p.units],
        distribution=m.Distribution(n_units=d["n_units"], n_missing=d["n_missing"],
                                    levels_used=d.get("levels_used"), mean=real(d.get("mean")),
                                    sd=real(d.get("sd"))),
        warnings=[warning(w) for w in p.warnings])


# --- Feature discovery -------------------------------------------------------------------------

def discovery_module_info(module: DiscoveryModule) -> m.DiscoveryModuleInfo:
    """The module's info with `allowed_schemes`: adaptive, blind unless it sees profiles, and
    its certified schemes."""
    info = module.info
    allowed = {"adaptive", *(() if info.uses_profiles else ("blind",)),
               *info.certified_schemes}
    return m.DiscoveryModuleInfo(
        name=info.name, version=info.version, uses_profiles=info.uses_profiles,
        artifact_kinds=sorted(info.artifact_kinds),
        params_schema=export.jsonable(dict(info.params_schema)),
        defaults=export.jsonable(dict(info.defaults)), description=info.description,
        score_description=info.score_description,
        certified_schemes=sorted(info.certified_schemes), allowed_schemes=sorted(allowed))


def selection(body: m.SelectKeys | m.SelectTopN | m.SelectAllStrong) -> discover.Selection:
    if isinstance(body, m.SelectKeys):
        return discover.Keys(keys=tuple(body.keys))
    if isinstance(body, m.SelectTopN):
        return discover.TopN(n=body.n, include_weak=body.include_weak)
    return discover.AllStrong(include_weak=body.include_weak)


def discovery_request(body: m.DiscoveryRequest) -> discover.DiscoveryRequest:
    sc = body.scheme
    return discover.DiscoveryRequest(
        module=body.module, params=dict(body.params),
        scheme=discover.SchemeRequest(
            type=sc.type, seed=sc.seed, cap=sc.cap, schedule=tuple(sc.schedule),
            strength=discover.StrengthSpec(**sc.strength.model_dump()),
            saturation_tol=sc.saturation_tol, redundancy_rho=sc.redundancy_rho),
        max_candidates=body.max_candidates, max_seconds_per_call=body.max_seconds_per_call,
        apply=body.apply,
        auto_selection=None if body.auto_selection is None else selection(body.auto_selection),
        name_prefix=body.name_prefix, sequence_field=body.sequence_field)


def _consumption(c: Mapping[str, Any]) -> m.Consumption:
    return m.Consumption(fraction=real(c["fraction"]), n_units=c["n_units"], steps=c["steps"],
                         stop=c["stop"])


def discovery_state(state: Mapping[str, Any]) -> m.DiscoveryState:
    """The DiscoveryState of `discover.discovery_state`."""
    return m.DiscoveryState(
        data=None if state["data"] is None else m.DiscoveryDataInfo(**state["data"]),
        applied=None if state["applied"] is None else m.AppliedDiscovery(**state["applied"]),
        runs=[m.RunSummary(run_id=r["run_id"], module=m.ModuleRef(**r["module"]),
                           stop=r["stop"], consumption=_consumption(r["consumption"]),
                           n_candidates=r["n_candidates"], n_strong=r["n_strong"],
                           applied=r["applied"], stale=r["stale"]) for r in state["runs"]])


def run_detail(d: Mapping[str, Any]) -> m.RunDetail:
    """The RunDetail of `discover.run_detail`: exactly its fields (I-7)."""
    rows = [m.CandidateRow(
        key=c["key"], label=c["label"], status=c["status"], drop_reason=c["drop_reason"],
        strength=real(c["strength"]), strength_by_step=[real(x) for x in c["strength_by_step"]],
        first_step=c["first_step"], score=real(c["score"]), support=c["support"],
        feature_name_preview=c["feature_name_preview"]) for c in d["candidates"]]
    return m.RunDetail(
        run_id=d["run_id"], module=m.ModuleRef(**d["module"]),
        params=export.jsonable(d["params"]), scheme=export.jsonable(d["scheme"]),
        sequence_field=d["sequence_field"], data=export.jsonable(d["data"]),
        consumption=_consumption(d["consumption"]),
        steps=[m.RunStep(index=st["index"], fraction=real(st["fraction"]),
                         n_units=st["n_units"], n_candidates=st["n_candidates"],
                         n_strong=st["n_strong"]) for st in d["steps"]],
        candidates=rows, diagnostics=export.jsonable(d["diagnostics"]),
        outcome_blind=d["outcome_blind"], applied=d["applied"], stale=d["stale"])


# --- Results -----------------------------------------------------------------------------------

def verdict(spec_id: str, outcome: TaskOutcome) -> m.Verdict:
    """The Verdict of a RAN T10 outcome."""
    v = outcome.value
    e = v.evidence
    ci = e.get("ci_rw")
    evidence = m.Evidence(g_rw=real(e.get("g_rw")),
                          ci_rw=None if ci is None else (real(ci[0]), real(ci[1])),
                          p=real(e.get("p")), power=real(e.get("power")),
                          power_source=e["power_source"], beta=real(e.get("beta")))
    return m.Verdict(spec_id=spec_id, hypothesis=outcome.hypothesis, label=v.label,
                     reason=v.reason, modifiers=sorted(v.modifiers), evidence=evidence)


def verdicts(results: Iterable[tuple[str, ResultSet]]) -> list[m.Verdict]:
    """Every RAN T10 outcome (the rows of the `verdicts` table), in spec order, then hypothesis
    order."""
    return [verdict(sid, o) for sid, rs in results for o in rs.outcomes.values()
            if o.task == "T10" and o.status == "RAN"]


def task_event(spec_id: str, outcome: TaskOutcome) -> dict[str, Any]:
    """The data of a `task.finished` event."""
    return m.EventTaskFinished(spec_id=spec_id, task=outcome.task,
                               hypothesis=outcome.hypothesis, status=outcome.status,
                               reason=outcome.reason).model_dump()


def table_infos(tables: Mapping[str, Sequence[Sequence[str]]]) -> list[m.TableInfo]:
    return [m.TableInfo(name=name, columns=list(export.HEADERS[name]), n_rows=len(rows))
            for name, rows in tables.items()]


# --- Experiment planning -----------------------------------------------------------------------

def preset_info(preset: plans.Preset) -> m.PresetInfo:
    return m.PresetInfo(name=preset.name, beta=real(preset.beta),
                        depth_spread=preset.depth_spread,
                        baseline=None if preset.baseline is None else list(preset.baseline),
                        source=preset.source, placeholder=preset.placeholder)


# plan_summary / plan_designs columns by type; every other one is a number ("" for None).
_TEXT_COLUMNS = frozenset({"plan", "choice_status"})
_INT_COLUMNS = frozenset({"required_units", "n_units", "d", "K", "choice_R", "R", "n_sim"})
_BOOL_COLUMNS = frozenset({"depth_can_reach_target", "reaches_target", "chosen"})


def _cell(column: str, text: str) -> Any:
    """A plan table cell as its JSON value: "" -> None, TRUE / FALSE -> booleans, counts ->
    int, other numbers -> `real` (inf as "Infinity")."""
    if column in _TEXT_COLUMNS:
        return text
    if text == "":
        return None
    if column in _BOOL_COLUMNS:
        return text == "TRUE"
    return int(text) if column in _INT_COLUMNS else real(float(text))


def plan_response(plan_id: str, tables: Mapping[str, Sequence[Sequence[str]]]) -> m.PlanResponse:
    """The cells of `data.export.plan_tables`, parsed by their column's type; assumption values
    stay as written."""
    def rows(name: str, parse: bool = True) -> list[dict[str, Any]]:
        columns = export.PLAN_SCHEMAS[name][1:]                  # without plan_id
        return [{c: _cell(c, x) if parse else x for c, x in zip(columns, r[1:], strict=True)}
                for r in tables[name]]

    return m.PlanResponse(plan_id=plan_id, summary=m.PlanSummary(**rows("plan_summary")[0]),
                          designs=[m.PlanDesign(**r) for r in rows("plan_designs")],
                          assumptions=[m.PlanAssumption(**r)
                                       for r in rows("plan_assumptions", parse=False)])
