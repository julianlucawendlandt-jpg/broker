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
from data.contracts import (BuildResult, ContractViolation, HypothesisDef, Manifest,
                            ManifestError, ReaderError, UnknownAdapter)

from . import models as m
from .errors import ApiError

# Exception -> (HTTP status, Problem.code, title); the first matching class wins.
DOMAIN_ERRORS: tuple[tuple[type[Exception], int, str, str], ...] = (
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
            if isinstance(exc, ManifestError | ContractViolation):
                problems = list(exc.problems)
            elif isinstance(exc, InvalidDataset):
                problems = list(exc.violations)
            else:
                problems = [str(exc)]
            return m.Problem(title=title, status=status, code=code,
                             detail=str(exc), problems=problems)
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


def adapter_info(adapter: Adapter) -> m.AdapterInfo:
    """Params in definition order; the whole catalog; every settable AnalysisSpec field with
    its default after merging the core's and the adapter's defaults."""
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
    return m.AdapterInfo(name=adapter.name, version=adapter.version, params=params,
                         catalog=[hypothesis_info(h) for h in catalog], settings=settings)


# --- Datasets and specs ------------------------------------------------------------------------

def _named(columns: Sequence[str], row: Sequence[Any]) -> dict[str, Any]:
    """A QC table row as {column: value}, without the leading `dataset` column."""
    return {c: v for c, v in zip(columns, row, strict=True) if c != "dataset"}


def qc_info(build: BuildResult, dataset_id: str) -> m.QCInfo:
    tables = qc.tables(build.qc, dataset_id)
    drops = [m.DropInfo(**_named(qc.UNITS_COLUMNS, r)) for r in tables["qc_units"]]
    reads = []
    for r in tables["qc_reads"]:
        row = _named(qc.READS_COLUMNS, r)
        row.update(median_reads=real(row["median_reads"]), mean_reads=real(row["mean_reads"]))
        reads.append(m.ReadsInfo(**row))
    return m.QCInfo(units_annotated=build.qc.units_annotated, units_kept=build.qc.units_kept,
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
        qc=qc_info(build, manifest.dataset_id), created_at=created_at,
        n_runs=0, latest_run=None)          # the registry fills both in on every read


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
