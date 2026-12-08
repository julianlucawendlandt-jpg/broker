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

import numpy as np
from pydantic import BaseModel

from core import planner
from core.types import (
    AnalysisSpec,
    InvalidDataset,
    InvalidPlan,
    InvalidSpec,
    ResultSet,
    TaskOutcome,
)
from data import discovery_runs, export, learned, materialize, plans, qc, specs
from data.adapters.base import Adapter
from data.adapters.build.drafts import Draft
from data.adapters.build.preview import FeaturePreviewResult
from data.adapters.build.validate import AdapterWarning, ValidationResult
from data.adapters.utils.definition import LOGIC_DIR
from data.adapters.utils.discovery import (
    DISCOVERY_CODES,
    BudgetExceeded,
    DiscoveryError,
    DiscoveryModule,
)
from data.adapters.utils.errors import (
    AdapterExists,
    DefinitionModified,
    DraftNotFound,
    DraftNotValidated,
    FeatureSpecExists,
    SpecError,
    StarlarkError,
)
from data.contracts import (
    BuildResult,
    ContractViolation,
    DataError,
    FeatureSelection,
    HypothesisDef,
    IncompatibleFeatures,
    Manifest,
    ManifestError,
    QCReport,
    ReaderError,
    UnknownAdapter,
    UnknownFeatureSpec,
)
from data.discovery.registry import DiscoveryModuleUnknown
from data.features import base as feature_specs
from sources.errors import SourceError
from storage import pulls as stored_pulls
from storage import snapshots as stored_snapshots
from storage.errors import (
    BlobCorrupted,
    BlobMissing,
    LineageChanged,
    NameTaken,
    NotFound,
    PullActive,
    RelpathError,
    SnapshotInUse,
    SnapshotInvalid,
    SnapshotNotCommitted,
    StatusConflict,
    TooLarge,
)

from . import models as m
from .errors import ApiError, ProblemError

# Exception -> (HTTP status, Problem.code, title); the first matching class wins (a
# StarlarkError's code is STARLARK_ + its kind).
DOMAIN_ERRORS: tuple[tuple[type[Exception], int, str, str], ...] = (
    (DefinitionModified, 500, "DEFINITION_MODIFIED", "Stored adapter modified after publish"),
    (SpecError, 422, "SPEC_INVALID", "Invalid adapter definition"),
    (StarlarkError, 422, "STARLARK_", "Starlark logic failed"),
    (AdapterExists, 409, "ADAPTER_EXISTS", "Adapter exists"),
    (FeatureSpecExists, 409, "FEATURE_SPEC_EXISTS", "Feature spec exists"),
    (DraftNotValidated, 409, "DRAFT_NOT_VALIDATED", "Draft not validated"),
    (DraftNotFound, 404, "NOT_FOUND", "Not found"),
    (ManifestError, 422, "MANIFEST_INVALID", "Invalid manifest"),
    (ReaderError, 422, "READER_ERROR", "Unreadable input file"),
    (ContractViolation, 422, "CONTRACT_VIOLATION", "Input contract violated"),
    (UnknownAdapter, 422, "UNKNOWN_ADAPTER", "Unknown adapter"),
    (UnknownFeatureSpec, 404, "UNKNOWN_FEATURE_SPEC", "Unknown feature spec"),
    (IncompatibleFeatures, 422, "INCOMPATIBLE_FEATURES", "Features do not fit the dataset"),
    (learned.LearnedSetNotFound, 422, "LEARNED_SET_NOT_FOUND", "Unknown learned set"),
    (learned.LearnedSetInvalid, 422, "LEARNED_SET_INVALID", "Invalid learned set"),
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
_LISTED = (ManifestError, ContractViolation, SpecError, RelpathError, SnapshotInvalid,
           IncompatibleFeatures, learned.LearnedSetInvalid)
# A DiscoveryError's HTTP status by its code (discovery spec 9.3); 422 for the others.
DISCOVERY_STATUS: dict[str, int] = {
    "DATA_STAGES_INVALID": 409, "FILE_OWNED_BY_DISCOVERY": 409, "RUN_NOT_FOUND": 404,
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


def default_catalog(adapter: Adapter) -> tuple[list[HypothesisDef], dict[str, Any]]:
    """(everything the adapter's default feature spec can offer, the merged settings defaults);
    an adapter without a default feature spec offers no catalog and its own defaults."""
    try:
        spec = feature_specs.default_for(adapter)
    except DataError:
        return [], specs.merge_settings(adapter.analysis_defaults, {})
    catalog = spec.catalog(dict(adapter.param_defaults), dict(spec.param_defaults),
                           _Everything())
    return catalog, specs.merge_settings(materialize.defaults(adapter, spec), {})


def feature_spec_info(spec: Any, default: bool,
                      published_at: str | None = None) -> m.FeatureSpecInfo:
    """A feature spec: identity, params, its own analysis defaults and every catalog entry it
    can offer (with the adapter's loader params at their defaults)."""
    from data.adapters import base as adapters
    try:
        loader = dict(adapters.get(spec.adapter).param_defaults)
    except DataError:
        loader = {}
    catalog = spec.catalog(loader, dict(spec.param_defaults), _Everything())
    return m.FeatureSpecInfo(
        name=spec.name, version=str(spec.version), kind=feature_specs.kind(spec),
        description=getattr(spec, "description", None) or None, published_at=published_at,
        adapter=spec.adapter, unit_contract=getattr(spec, "unit_contract", None),
        definition_hash=feature_specs.definition_hash(spec), default=default,
        param_defaults=export.jsonable(dict(spec.param_defaults)),
        analysis_defaults=export.jsonable(dict(spec.analysis_defaults)),
        catalog=[hypothesis_info(h) for h in catalog])


def learned_set_info(ls: learned.LearnedSet) -> m.LearnedSetInfo:
    keys = m.LearnedFeatureInfo.model_fields
    return m.LearnedSetInfo(
        id=ls.id, adapter=ls.adapter["name"], unit_contract=ls.adapter["unit_contract"],
        scorer=ls.scorer["kind"], exclusion=ls.exclusion, consumption_key=ls.key,
        n_consumed=int(ls.data["consumption"]["n"]), outcome_blind=ls.outcome_blind,
        source=export.jsonable(dict(ls.data["source"])),
        discovery=export.jsonable(dict(ls.data["discovery"])),
        features=[m.LearnedFeatureInfo(**{k: f[k] for k in keys if k in f})
                  for f in ls.features])


def features_used(build: BuildResult) -> m.FeaturesUsed | None:
    """The features of a build (from its provenance), with the learned sets' exclusions."""
    rec = build.dataset.provenance.get("features")
    if rec is None:
        return None
    return m.FeaturesUsed(
        name=rec["name"], version=str(rec["version"]), kind=rec["kind"],
        definition_hash=rec.get("definition_hash"), params=export.jsonable(dict(rec["params"])),
        learned_sets=list(rec["learned_sets"]),
        exclusions={k: {kk: int(vv) for kk, vv in v.items()}
                    for k, v in build.exclusions.items()})


def feature_selection(body: m.FeatureSelection | None) -> FeatureSelection | None:
    """The data FeatureSelection of a request's `features` (None when omitted)."""
    if body is None:
        return None
    return FeatureSelection(spec=body.spec, version=body.version, params=dict(body.params),
                            learned_sets=tuple(body.learned_sets))


def default_features(adapter: Adapter) -> m.FeatureSpecRef | None:
    """The adapter's default feature spec (None if it has none)."""
    try:
        spec = feature_specs.default_for(adapter)
    except DataError:
        return None
    return m.FeatureSpecRef(name=spec.name, version=str(spec.version))


def stored_adapter_info(adapter: Adapter, published_at: str | None = None) -> m.StoredAdapterInfo:
    """Params in definition order; every settable AnalysisSpec field with its default after
    merging the core's, the adapter's and its default feature spec's defaults; the default
    feature spec; kind, and for a stored adapter its definition_hash, description, unit,
    positions, published_at and spec_version. The catalog is the feature specs' (9.2)."""
    params = [m.ParamInfo(name=k, type=_param_type(k, v),
                          default=export.jsonable(v))
              for k, v in adapter.param_defaults.items()]
    _, defaults = default_catalog(adapter)
    fields = m.AnalysisSettings.model_fields
    settings = [m.SettingInfo(name=k,
                              type=_setting_type(fields[k].annotation),
                              default=export.jsonable(v))
                for k, v in defaults.items() if k not in specs.DERIVED]
    stored = getattr(adapter, "kind", None) == "stored"
    spec = adapter.spec if stored else None
    return m.StoredAdapterInfo(
        name=adapter.name, version=adapter.version, params=params, settings=settings,
        default_features=default_features(adapter), kind="stored" if stored else "builtin",
        spec_version=spec.spec_version if stored else None,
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
            build: BuildResult, created_at: str, table: Any = None) -> m.Dataset:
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
        unit_fields=([] if table is None
                     else [m.UnitField(name=c.name, type=c.type) for c in table.columns]),
        qc=qc_info(build.qc, manifest.dataset_id), warnings=dataset_warnings(manifest, build),
        created_at=created_at, n_runs=0, latest_run=None)   # the registry fills in the runs


def dataset_warnings(manifest: Manifest, build: BuildResult) -> list[m.Warning]:
    """ADAPTER_VERSION_NOT_PINNED for a stored adapter the manifest does not pin;
    FEATURE_PARAM_IN_PARAMS for each feature param written in [params] (separation spec
    5.2)."""
    out = []
    if build.dataset.provenance.get("adapter_kind") == "stored" and not manifest.adapter_pinned:
        name, version = build.adapter
        out.append(m.Warning(code="ADAPTER_VERSION_NOT_PINNED", feature=None,
                             message=f"[dataset] sets no adapter_version; built with the "
                                     f"latest version of {name}, {version}"))
    from data.adapters import base as adapters
    try:
        legacy = materialize.legacy_params(manifest, adapters.get(*build.adapter))
    except DataError:
        legacy = []
    out += [m.Warning(code="FEATURE_PARAM_IN_PARAMS", feature=None,
                      message=f"[params] {k} is a feature param; move it to [features.params]")
            for k in legacy]
    return out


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
        discovery=None if d.discovery is None else m.AppliedDiscovery(**d.discovery))


def featurespec_draft_info(d: Draft, active_job: m.JobRef | None) -> m.FeatureSpecDraftInfo:
    """The FeatureSpecDraftInfo of a feature spec draft."""
    last = d.last_validation
    return m.FeatureSpecDraftInfo(
        id=d.id, name=d.name, version=d.version,
        base=None if d.base is None else m.AdapterRef(name=d.base[0], version=d.base[1]),
        adapter=None if d.adapter is None else m.AdapterRef(name=d.adapter[0],
                                                            version=d.adapter[1]),
        created_at=d.created_at, updated_at=d.updated_at,
        files=[m.FileInfo(path=p, size=n) for p, n in d.files], content_hash=d.content_hash,
        last_validation=None if last is None else m.ValidationSummary(**last),
        problems=spec_problems(d.problems), active_job=active_job)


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


def selection(body: m.SelectKeys | m.SelectTopN | m.SelectAllStrong
              ) -> discovery_runs.Selection:
    if isinstance(body, m.SelectKeys):
        return discovery_runs.Keys(keys=tuple(body.keys))
    if isinstance(body, m.SelectTopN):
        return discovery_runs.TopN(n=body.n, include_weak=body.include_weak)
    return discovery_runs.AllStrong(include_weak=body.include_weak)


def discovery_request(body: m.DiscoveryRequest) -> discovery_runs.DiscoveryRequest:
    sc = body.scheme
    return discovery_runs.DiscoveryRequest(
        module=body.module, params=dict(body.params),
        scheme=discovery_runs.SchemeRequest(
            type=sc.type, seed=sc.seed, cap=sc.cap, schedule=tuple(sc.schedule),
            strength=discovery_runs.StrengthSpec(**sc.strength.model_dump()),
            saturation_tol=sc.saturation_tol, redundancy_rho=sc.redundancy_rho),
        max_candidates=body.max_candidates, max_seconds_per_call=body.max_seconds_per_call,
        name_prefix=body.name_prefix, sequence_field=body.sequence_field)


def _consumption(c: Mapping[str, Any]) -> m.Consumption:
    return m.Consumption(fraction=real(c["fraction"]), n_units=c["n_units"], steps=c["steps"],
                         stop=c["stop"])


def run_summary(r: Mapping[str, Any]) -> m.RunSummary:
    """A row of `discovery_runs.list_runs`."""
    return m.RunSummary(run_id=r["run_id"], dataset_id=r["dataset_id"], adapter=r["adapter"],
                        module=m.ModuleRef(**r["module"]), stop=r["stop"],
                        consumption=_consumption(r["consumption"]),
                        n_candidates=r["n_candidates"], n_strong=r["n_strong"],
                        created_at=r["created_at"])


def run_detail(d: Mapping[str, Any]) -> m.RunDetail:
    """The RunDetail of `discovery_runs.run_detail`: exactly its fields (I-7)."""
    rows = [m.CandidateRow(
        key=c["key"], label=c["label"], status=c["status"], drop_reason=c["drop_reason"],
        strength=real(c["strength"]), strength_by_step=[real(x) for x in c["strength_by_step"]],
        first_step=c["first_step"], score=real(c["score"]), support=c["support"],
        feature_name_preview=c["feature_name_preview"]) for c in d["candidates"]]
    return m.RunDetail(
        run_id=d["run_id"], dataset_id=d["dataset_id"], adapter=d["adapter"],
        module=m.ModuleRef(**d["module"]),
        params=export.jsonable(d["params"]), scheme=export.jsonable(d["scheme"]),
        sequence_field=d["sequence_field"], data=export.jsonable(d["data"]),
        consumption=_consumption(d["consumption"]),
        steps=[m.RunStep(index=st["index"], fraction=real(st["fraction"]),
                         n_units=st["n_units"], n_candidates=st["n_candidates"],
                         n_strong=st["n_strong"]) for st in d["steps"]],
        candidates=rows, diagnostics=export.jsonable(d["diagnostics"]),
        outcome_blind=d["outcome_blind"])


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


# --- Exploration and feature preview (separation spec 7.1, 7.5) ----------------------------------

def unit_page(table: Any, offset: int, limit: int,
              columns: Sequence[str] | None) -> m.UnitPage:
    page = table.page(offset, limit, columns)
    return m.UnitPage(columns=[m.UnitField(name=c.name, type=c.type) for c in page.columns],
                      rows=[[_json_value(v) for v in r] for r in page.rows], offset=offset,
                      limit=limit, total=len(table.rows))


def _json_value(v: Any) -> Any:
    return real(v) if isinstance(v, float) else export.jsonable(v)


def dataset_profile(p: Any, dataset_id: str) -> m.DatasetProfile:
    return m.DatasetProfile(
        n_units=p.n_units, n_groups=p.n_groups,
        units_per_group={k: real(v) for k, v in p.units_per_group.items()},
        replicates=[m.ReplicateInfo(id=i, kind=k, parent=par) for i, k, par in p.replicates],
        channels=list(p.channels), qc=qc_info(p.qc, dataset_id),
        columns=[m.ColumnProfile(
            name=c.name, type=c.type, n_missing=c.n_missing, n_distinct=c.n_distinct,
            numeric=None if c.numeric is None else {k: real(v) for k, v in c.numeric.items()},
            text_length=(None if c.text_length is None
                         else {k: real(v) for k, v in c.text_length.items()}),
            values=(None if c.values is None
                    else [m.ValueCount(value=_json_value(v), count=n) for v, n in c.values]))
            for c in p.columns])


def _missing(feature: Any) -> int:
    """Units whose values are all missing (NaN for CONTINUOUS, -1 for categorical)."""
    out = 0
    for v in feature.values:
        a = np.asarray(v)
        if a.size and (np.all(np.isnan(a)) if a.dtype.kind == "f" else
                       feature.kind != "BINARY" and np.all(a < 0)):
            out += 1
    return out


def _constant(feature: Any) -> bool:
    first = None
    for v in feature.values:
        a = np.asarray(v)
        if first is None:
            first = a
        elif a.shape != first.shape or not np.array_equal(a, first, equal_nan=True):
            return False
    return True


def features_preview(manifest: Manifest, build: BuildResult) -> m.FeaturesPreview:
    ds = build.dataset
    rec = ds.provenance.get("features") or {}
    learned_of: dict[str, str] = {}
    for id in rec.get("learned_sets", ()):
        for f in learned.load(id).features:
            learned_of[f["name"]] = id
    spec = f"{rec.get('name')} {rec.get('version')}" if rec else build.adapter[0]
    roles = dict(build.roles) or specs.default_roles(ds)
    features = [m.FeatureInfo(name=n, source=learned_of.get(n, spec), kind=f.kind,
                              n_columns=f.n_columns,
                              allowed_roles=sorted(roles.get(n, ())),
                              n_missing=_missing(f), constant=_constant(f))
                for n, f in [*sorted(ds.covariates.items()), *sorted(ds.hypotheses.items())]]
    return m.FeaturesPreview(features_used=features_used(build), features=features,
                             strata=sorted(ds.strata),
                             catalog=[hypothesis_info(h) for h in build.catalog],
                             warnings=dataset_warnings(manifest, build))
