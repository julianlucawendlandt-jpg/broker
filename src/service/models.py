"""Layer 0: the request and response models of the API. They are the contract: the OpenAPI
schema, and with it every generated client, comes from them.

Field names are those of the core and data types. Every model forbids extra fields. Real-valued
results are `Real`: a finite number, or "Infinity" / "-Infinity" / "NaN" (JSON has neither
infinity nor NaN); `null` means absent.
"""
from __future__ import annotations

import os
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, field_validator

Real = FiniteFloat | Literal["Infinity", "-Infinity", "NaN"]
Json = Any

RunStatus = Literal["QUEUED", "RUNNING", "SUCCEEDED", "FAILED", "CANCELLED"]
TERMINAL: tuple[str, ...] = ("SUCCEEDED", "FAILED", "CANCELLED")
ErrorCode = Literal[
    "MANIFEST_INVALID", "READER_ERROR", "CONTRACT_VIOLATION", "UNKNOWN_ADAPTER",
    "INVALID_DATASET", "INVALID_SPEC", "REQUEST_INVALID", "UPLOAD_INVALID", "UPLOAD_TOO_LARGE",
    "NOT_FOUND", "RUN_NOT_FINISHED", "CONFLICT", "LOCAL_PATHS_DISABLED", "INTERNAL"]

# The core's codes (core.verdict, core.planner), as named schemas: a generated client gets one
# type per enum. test_service_contract checks them against the core's source.
type VerdictLabel = Literal["RECOVERABLE", "UNDERPOWERED", "ABSENT_AT_ADEQUATE_POWER",
                            "NON_IDENTIFIABLE", "NOT_EVALUATED"]
type Modifier = Literal["TRANSFER_INCONSISTENT", "TRANSFER_IMPRECISE", "MULTINOMIAL_COMPATIBLE",
                        "RESOLUTION_LIMITED", "WEAKLY_IDENTIFIED", "POWER_FROM_FORECAST",
                        "POWER_UNKNOWN"]
type SkipReason = Literal["NO_CROSS_PAIR", "NO_HELD_OUT_GROUP", "NO_DISPERSION", "NOT_APPLICABLE",
                          "NO_PLANT", "NO_MECHANISTIC_MODEL", "UPSTREAM_FAILED", "RECOVERABLE"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _drop_default(schema: dict[str, Any]) -> None:
    schema.pop("default", None)


def _optional() -> Any:
    """A field that may be omitted. Omitted means "not set" (`model_dump(exclude_unset=True)`),
    so the schema shows no default; `null` is valid only where the type allows it."""
    return Field(default=None, json_schema_extra=_drop_default)


# --- Errors ------------------------------------------------------------------------------------

class Problem(Model):
    """Every 4xx and 5xx body (RFC 9457 shape) and the data of a `run.error` event."""
    type: str = "about:blank"
    title: str
    status: int
    code: ErrorCode
    detail: str
    problems: list[str] = []


# --- Service and adapters ----------------------------------------------------------------------

class Health(Model):
    status: Literal["OK"] = "OK"
    api_version: str
    core_version: str
    data_version: str


class ParamInfo(Model):
    name: str
    type: Literal["int", "float", "bool", "str", "list"]
    default: Json


class HypothesisInfo(Model):
    name: str
    components: list[str]
    stratum: str | None
    extra_baseline: list[str]
    description: str


class SettingInfo(Model):
    name: str
    type: Literal["int", "float", "str", "list", "object", "int|null", "str|null"]
    default: Json


class AdapterInfo(Model):
    name: str
    version: str
    params: list[ParamInfo]              # adapter.param_defaults, in definition order
    catalog: list[HypothesisInfo]        # every catalog entry the adapter can offer
    settings: list[SettingInfo]          # the AnalysisSpec fields a user may set, with defaults


# --- Datasets ----------------------------------------------------------------------------------

class RegisterDataset(Model):
    manifest_path: str                   # absolute path on the server's machine

    @field_validator("manifest_path")
    @classmethod
    def _absolute(cls, value: str) -> str:
        if not os.path.isabs(value):
            raise ValueError("manifest_path must be an absolute path")
        return value


class ReplicateInfo(Model):
    id: str
    kind: Literal["INDEPENDENT", "PSEUDO"]
    parent: str | None


class DropInfo(Model):
    unit_id: str
    reason: str


class ReadsInfo(Model):
    replicate: str
    channel: str
    total: int
    assigned: int
    out_of_window: int
    unknown_unit: int
    dropped_unit: int
    median_reads: Real
    mean_reads: Real


class QCInfo(Model):
    units_annotated: int
    units_kept: int
    drops: list[DropInfo]
    reads: list[ReadsInfo]


class AdapterRef(Model):
    name: str
    version: str


class RunRef(Model):
    id: str
    status: RunStatus


class Dataset(Model):
    id: str
    dataset_id: str
    adapter: AdapterRef
    source: Literal["PATH", "UPLOAD"]
    manifest_path: str
    fingerprint: str
    dataset_hash: str
    n_units: int
    n_groups: int
    replicates: list[ReplicateInfo]
    channels: list[str]
    hypotheses: list[HypothesisInfo]     # the catalog available in this dataset
    manifest_analysis: dict[str, Json]   # the manifest's [analysis] table, as written
    qc: QCInfo
    created_at: str
    n_runs: int                          # the dataset's runs, at the time of the response
    latest_run: RunRef | None            # the most recently created of them


# --- Settings and spec preview -----------------------------------------------------------------

class DesignSpace(Model):
    replicates: list[int]
    depth_multipliers: list[float]
    channels: list[str]


class Prices(Model):
    per_library: float
    per_million_reads: float
    per_channel: dict[str, float]


class AnalysisSettings(Model):
    """Overrides of the manifest's [analysis] table; every field may be omitted. The fields are
    exactly the AnalysisSpec fields `data.specs.merge_settings` accepts."""
    hypotheses: list[str] = _optional()
    baseline_covariates: list[str] = _optional()
    strata: str | None = _optional()
    delta_star: float = _optional()
    alpha: float = _optional()
    power_target: float = _optional()
    n_folds: int | None = _optional()
    bin_widths: list[int] = _optional()
    depth_fractions: list[float] = _optional()
    agreement_threshold: float = _optional()
    min_total: int = _optional()
    prior_sd: float = _optional()
    se_max: float = _optional()
    n_perm: int = _optional()
    n_boot: int = _optional()
    n_sim: int = _optional()
    design_space: DesignSpace = _optional()
    prices: Prices = _optional()
    metric: str = _optional()
    seed: int = _optional()


class SpecInfo(Model):
    spec_id: str
    hypotheses: list[str]
    bundles: dict[str, list[str]]
    baseline_covariates: list[str]
    strata: str | None
    n_folds: int | None
    n_tasks: int                         # 4 + 7 x number of hypotheses
    spec: dict[str, Json]                # every AnalysisSpec field, as in run.json


class SpecPreview(Model):
    specs: list[SpecInfo]
    n_tasks: int


# --- Runs and events ---------------------------------------------------------------------------

class CreateRun(Model):
    dataset: str
    settings: AnalysisSettings = Field(default_factory=AnalysisSettings)


class CurrentTask(Model):
    spec_id: str
    task: str
    hypothesis: str | None


class Progress(Model):
    specs_total: int
    specs_done: int = 0
    tasks_total: int
    tasks_done: int = 0
    current: CurrentTask | None = None


class Run(Model):
    id: str
    dataset: str
    status: RunStatus
    settings: dict[str, Json]            # the effective [analysis] mapping used
    spec_ids: list[str]
    progress: Progress
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None
    error: Problem | None = None


class EventRunStatus(Model):
    """`run.status`: on every status change."""
    status: RunStatus


class EventTaskFinished(Model):
    """`task.finished`: after each planner node. `reason` is null if RAN, a SkipReason if
    SKIPPED, and the error ("Type: message") if FAILED."""
    spec_id: str
    task: str
    hypothesis: str | None
    status: Literal["RAN", "SKIPPED", "FAILED"]
    reason: str | None


class EventSpecFinished(Model):
    """`spec.finished`: after each spec's ResultSet exists."""
    spec_id: str


class EventRunError(Problem):
    """`run.error`: the run's Problem, sent before `run.status` FAILED."""


EVENTS: dict[str, type[Model]] = {"run.status": EventRunStatus,
                                  "task.finished": EventTaskFinished,
                                  "spec.finished": EventSpecFinished,
                                  "run.error": EventRunError}


# --- Results -----------------------------------------------------------------------------------

class Evidence(Model):
    g_rw: Real | None
    ci_rw: tuple[Real, Real] | None
    p: Real | None
    power: Real | None
    power_source: Literal["SIMULATION", "FORECAST", "NONE"]
    beta: Real | None


class Verdict(Model):
    spec_id: str
    hypothesis: str
    label: VerdictLabel
    reason: SkipReason | None            # set only for NOT_EVALUATED
    modifiers: list[Modifier]            # sorted
    evidence: Evidence


class TableInfo(Model):
    name: str
    columns: list[str]
    n_rows: int


class TablePage(Model):
    name: str
    columns: list[str]
    rows: list[list[str]]
    offset: int
    limit: int
    total: int
