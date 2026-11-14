"""Layer 1: data and core objects -> the API's models.

Pure functions. Values are taken from the public data and core functions that produce them
(`data.qc.tables`, `data.export.spec_record`, `data.specs.merge_settings`, ...), never recomputed.
"""
from __future__ import annotations

import math
import typing
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from pydantic import BaseModel

from core import planner
from core.types import AnalysisSpec, InvalidDataset, InvalidSpec, ResultSet, TaskOutcome
from data import export, qc, specs
from data.adapters.base import Adapter
from data.adapters.build.drafts import Draft
from data.adapters.build.preview import FeaturePreviewResult
from data.adapters.build.validate import AdapterWarning, ValidationResult
from data.adapters.utils.definition import LOGIC_DIR
from data.adapters.utils.errors import (AdapterExists, DefinitionModified, DraftNotFound,
                                        DraftNotValidated, SpecError, StarlarkError)
from data.contracts import (BuildResult, ContractViolation, HypothesisDef, Manifest,
                            ManifestError, QCReport, ReaderError, UnknownAdapter)

from . import models as m
from .errors import ApiError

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
)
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
    """The Problem of an exception: an ApiError as it declares, a data or core input error by
    DOMAIN_ERRORS, anything else 500 INTERNAL with the exception's type and message."""
    if isinstance(exc, ApiError):
        return m.Problem(title=exc.title, status=exc.status, code=exc.code,
                         detail=exc.detail, problems=list(exc.problems))
    for cls, status, code, title in DOMAIN_ERRORS:
        if isinstance(exc, cls):
            if isinstance(exc, ManifestError | ContractViolation | SpecError):
                problems = list(exc.problems)
            elif isinstance(exc, InvalidDataset):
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


def dataset(id: str, source: str, manifest_path: str, manifest: Manifest, build: BuildResult,
            created_at: str) -> m.Dataset:
    ds = build.dataset
    return m.Dataset(
        id=id, dataset_id=manifest.dataset_id,
        adapter=m.AdapterRef(name=build.adapter[0], version=build.adapter[1]),
        source=source, manifest_path=manifest_path,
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


def draft_info(d: Draft, active_job: str | None) -> m.DraftInfo:
    """The DraftInfo of a draft whose running validation job (if any) is `active_job`."""
    last = d.last_validation
    return m.DraftInfo(
        id=d.id, name=d.name, version=d.version,
        base=None if d.base is None else m.AdapterRef(name=d.base[0], version=d.base[1]),
        created_at=d.created_at, updated_at=d.updated_at,
        files=[m.FileInfo(path=p, size=n) for p, n in d.files], content_hash=d.content_hash,
        last_validation=None if last is None else m.ValidationSummary(**last),
        problems=spec_problems(d.problems),
        active_job=None if active_job is None else m.JobRef(job_id=active_job))


def validation_report(r: ValidationResult) -> m.ValidationReport:
    dataset = None
    if r.dataset is not None:
        s = r.dataset
        dataset = m.DatasetSummary(
            n_units=s.n_units, n_positions=s.n_positions, replicates=list(s.replicates),
            channels=list(s.channels),
            features=[m.FeatureSummary(name=f.name, role=f.role, kind=f.kind,
                                       n_columns=f.n_columns) for f in s.features],
            catalog=[m.CatalogEntry(name=n, components=list(c)) for n, c in s.catalog])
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
