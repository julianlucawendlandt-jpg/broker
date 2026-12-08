"""Layer 0: the request and response models of the API. They are the contract: the OpenAPI
schema, and with it every generated client, comes from them.

Field names are those of the core and data types. Every model forbids extra fields. Real-valued
results are `Real`: a finite number, or "Infinity" / "-Infinity" / "NaN" (JSON has neither
infinity nor NaN); `null` means absent.
"""
from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat

Real = FiniteFloat | Literal["Infinity", "-Infinity", "NaN"]
Json = Any

RunStatus = Literal["QUEUED", "RUNNING", "SUCCEEDED", "FAILED", "CANCELLED"]
TERMINAL: tuple[str, ...] = ("SUCCEEDED", "FAILED", "CANCELLED")
ErrorCode = Literal[
    "MANIFEST_INVALID", "READER_ERROR", "CONTRACT_VIOLATION", "UNKNOWN_ADAPTER",
    "INVALID_DATASET", "INVALID_SPEC", "REQUEST_INVALID", "UPLOAD_INVALID", "UPLOAD_TOO_LARGE",
    "NOT_FOUND", "RUN_NOT_FINISHED", "CONFLICT", "INTERNAL",
    # the adapter builder (docs/ADAPTER_BUILDER_SPEC_CHANGES.md)
    "SPEC_INVALID", "STARLARK_SYNTAX", "STARLARK_LOAD_FORBIDDEN", "STARLARK_RUNTIME",
    "STARLARK_TYPE", "STARLARK_CONTRACT", "LIMIT_EXCEEDED", "WORKER_FAILED", "ADAPTER_EXISTS",
    "DRAFT_NOT_VALIDATED", "DEFINITION_MODIFIED",
    # feature discovery (docs/DISCOVERY_SPEC_CHANGES.md)
    "DISCOVERY_MODULE_UNKNOWN", "PARAMS_INVALID", "SCHEME_NOT_ALLOWED", "SCHEME_NOT_CERTIFIED",
    "DISCOVERY_DATA_MISSING", "DATA_STAGES_INVALID", "JOB_ACTIVE", "RUN_NOT_FOUND", "RUN_STALE",
    "CANDIDATE_UNKNOWN", "FEATURE_NAME_CLASH", "YAML_NOT_EDITABLE", "FILE_OWNED_BY_DISCOVERY",
    "PAYLOAD_TOO_LARGE", "DISCOVERY_MODULE_CONTRACT_VIOLATION", "DISCOVERY_MODULE_FAILED",
    "DISCOVERY_BUDGET_EXCEEDED",
    # experiment planning (docs/PLANNING_SPEC_CHANGES.md)
    "PLAN_INVALID",
    # feature specs and learned sets (separation spec)
    "UNKNOWN_FEATURE_SPEC", "INCOMPATIBLE_FEATURES", "LEARNED_SET_NOT_FOUND",
    "LEARNED_SET_INVALID",
    # snapshots, sources and pulls (docs/STORAGE.md)
    "SNAPSHOT_NOT_COMMITTED", "SNAPSHOT_IN_USE", "PULL_ACTIVE", "LINEAGE_CHANGED",
    "SECRETS_UNAVAILABLE", "BLOB_CORRUPTED", "BLOB_MISSING", "EGRESS_REFUSED", "PULL_TIMEOUT",
    "PULL_LIMIT", "PULL_TOO_LARGE", "PULL_FORMAT", "UPSTREAM_ERROR", "INTERRUPTED",
    "COMMIT_INTERRUPTED", "EXPIRED"]
JobStatus = RunStatus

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

class SourceLocation(Model):
    """Where in a draft's files a problem lies: the file relative to the definition directory
    (`logic/features.star`), 1-based line and column where known."""
    path: str
    line: int | None
    column: int | None


class Problem(Model):
    """Every 4xx and 5xx body (RFC 9457 shape) and the data of a `run.error` event. `location`
    is set for a Starlark error whose file is known (AC-46), else null."""
    type: str = "about:blank"
    title: str
    status: int
    code: ErrorCode
    detail: str
    problems: list[str] = []
    location: SourceLocation | None = None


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
    """An adapter: its loader params and settings. Its catalog is its feature specs'
    (`GET /feature-specs?adapter=`; separation spec 9.2)."""
    name: str
    version: str
    params: list[ParamInfo]              # adapter.param_defaults, in definition order
    settings: list[SettingInfo]          # the AnalysisSpec fields a user may set, with defaults
    default_features: FeatureSpecRef | None = None   # the default feature spec, if any


class StoredAdapterInfo(AdapterInfo):
    """An adapter of `GET /adapters`: AdapterInfo plus what the builder shows. A built-in
    adapter has no definition_hash, description, unit, positions, published_at or
    spec_version."""
    kind: Literal["builtin", "stored"]
    spec_version: int | None = None      # 1: features in adapter.yaml; 2: loading only
    definition_hash: str | None
    description: str | None
    unit: str | None
    positions: str | None
    published_at: str | None


class Warning(Model):
    """A finding that never blocks (adapter builder spec section 9.2)."""
    code: Literal["FEATURE_CONSTANT_WITHIN_UNITS", "FEATURE_EQUALS_BASELINE", "LOW_SUPPORT",
                  "SINGLETON_GROUPS", "LARGE_DESIGN", "FIXTURE_TOO_SMALL",
                  "ADAPTER_VERSION_NOT_PINNED", "LEARNED_FEATURE_SPARSE",
                  "FIXTURE_ALL_DROPPED", "UNDECLARED_FILES", "FEATURE_PARAM_IN_PARAMS"]
    message: str
    feature: str | None


# --- Snapshots, sources and pulls (docs/STORAGE.md) ---------------------------------------------

Label = Annotated[str, Field(min_length=1, max_length=200)]
Secret = Annotated[str, Field(min_length=1)]
SnapshotStatus = Literal["PENDING", "COMMITTING", "COMMITTED", "FAILED"]
SnapshotOrigin = Literal["UPLOAD", "PULL"]
PullStatus = Literal["QUEUED", "RUNNING", "SUCCEEDED", "FAILED"]


class CreateSnapshot(Model):
    label: Label | None = None


class SourceRef(Model):
    id: str
    name: str


class SnapshotRef(Model):
    id: str
    origin: SnapshotOrigin
    label: str | None


class Snapshot(Model):
    """An immutable set of files once COMMITTED. While PENDING, `n_files` and `total_bytes`
    count the staged files; `error` holds why the last commit failed."""
    id: str
    status: SnapshotStatus
    origin: SnapshotOrigin
    label: str | None
    source: SourceRef | None             # pulls only; null once the source is deleted
    pull_id: str | None
    parent_id: str | None
    manifest_dataset: str | None         # [dataset] id, once committed
    manifest_adapter: str | None
    n_files: int
    total_bytes: int
    created_at: str
    committed_at: str | None
    expires_at: str | None
    error: Problem | None
    warnings: list[Warning]              # UNDECLARED_FILES


class SnapshotFile(Model):
    relpath: str
    size: int
    digest: str | None                   # null while PENDING
    declared: bool | None                # named by the manifest; null while PENDING


class SnapshotId(Model):
    snapshot_id: str                     # a COMMITTED snapshot


class CreateSource(Model):
    """`secret` is write-only: responses carry `has_secret` only."""
    name: Label
    connector: str
    config: dict[str, Json]
    secret: Secret = _optional()
    manifest_template: str = _optional()       # default: the connector's template


class PatchSource(Model):
    """Any of the create fields; `"secret": null` removes the secret."""
    name: Label = _optional()
    connector: str = _optional()
    config: dict[str, Json] = _optional()
    secret: Secret | None = _optional()
    manifest_template: str = _optional()


class Source(Model):
    id: str
    name: str
    connector: str
    config: dict[str, Json]
    has_secret: bool
    manifest_template: str
    acquisition_hash: str
    created_at: str
    updated_at: str


class StartPull(Model):
    new_lineage: bool = False            # start without a parent (section 9.3 of STORAGE.md)


class Pull(Model):
    id: str
    source_id: str
    status: PullStatus
    new_lineage: bool
    parent_snapshot_id: str | None
    snapshot_id: str | None              # the parent when `unchanged`
    unchanged: bool | None
    stats: dict[str, int] | None
    error: Problem | None
    created_at: str
    started_at: str | None
    finished_at: str | None


class EventPullStatus(Model):
    """`pull.status`: on every status change of a pull."""
    status: PullStatus


class EventPullProgress(Model):
    """`pull.progress`: what the connector is doing, with its counts so far."""
    message: str
    counts: dict[str, int]


class EventPullError(Problem):
    """`pull.error`: the pull's Problem, sent before `pull.status` FAILED."""


PULL_EVENTS: dict[str, type[Model]] = {"pull.status": EventPullStatus,
                                       "pull.progress": EventPullProgress,
                                       "pull.error": EventPullError}


# --- Datasets ----------------------------------------------------------------------------------

class RegisterDataset(Model):
    snapshot_id: str                     # a COMMITTED snapshot
    label: Label | None = None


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


class UnitField(Model):
    name: str
    type: Literal["bool", "int", "float", "text", "json"]


class Dataset(Model):
    id: str
    dataset_id: str
    adapter: AdapterRef
    snapshot: SnapshotRef                # the files it was built from
    label: str | None
    fingerprint: str
    dataset_hash: str
    n_units: int
    n_groups: int
    replicates: list[ReplicateInfo]
    channels: list[str]
    hypotheses: list[HypothesisInfo] = Field(   # the default feature spec's catalog
        json_schema_extra={"deprecated": True,
                           "description": "Deprecated: the catalog of the default feature "
                                          "spec; use GET /feature-specs and "
                                          "POST /datasets/{id}/features/preview."})
    unit_fields: list[UnitField] = Field(default_factory=list)   # the unit table's columns
    manifest_analysis: dict[str, Json]   # the manifest's [analysis] table, as written
    qc: QCInfo
    warnings: list[Warning]              # ADAPTER_VERSION_NOT_PINNED for a stored adapter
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
    evidence: str = _optional()          # REPLICATES or GROUPS (SC-47)
    null: str = _optional()              # POSITIONS or UNITS
    multiplicity: str = _optional()      # NONE or HOLM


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

class FeatureSelection(Model):
    """Which features a build uses, over the manifest's [features] table field by field:
    `spec` and `version` when set, `params` key by key, `learned_sets` when not empty. Omitted:
    the manifest's [features], else the adapter's default feature spec."""
    spec: str | None = None
    version: str | None = None
    params: dict[str, Json] = Field(default_factory=dict)
    learned_sets: list[str] = Field(default_factory=list)


class FeaturesUsed(Model):
    """The features of a build: the feature spec, its resolved params, the learned sets and
    per learned set the units it masked or dropped."""
    name: str
    version: str
    kind: str
    definition_hash: str | None
    params: dict[str, Json]
    learned_sets: list[str]
    exclusions: dict[str, dict[str, int]]


class PreviewSpecs(AnalysisSettings):
    """AnalysisSettings and, optionally, the features to build the dataset with."""
    features: FeatureSelection | None = _optional()


class CreateRun(Model):
    dataset: str
    settings: AnalysisSettings = Field(default_factory=AnalysisSettings)
    features: FeatureSelection | None = None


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
    features: FeaturesUsed | None = None     # the build's features (null: not built yet)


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


# --- Adapter builder (docs/ADAPTER_BUILDER_SPEC_CHANGES.md) --------------------------------------

class CreateDraft(Model):
    name: str
    version: str
    base: AdapterRef | None = None       # copy this published stored adapter


class RenameDraft(Model):
    name: str
    version: str


class FileInfo(Model):
    path: str
    size: int


class ValidationSummary(Model):
    job_id: str
    content_hash: str
    ok: bool
    finished_at: str


JobKind = Literal["validate", "discover", "step_discovery"]


class JobRef(Model):
    job_id: str
    kind: JobKind                        # validate: an adapter or feature spec draft


class Job(Model):
    """A job of `POST .../validate`, `POST /discovery/runs` or `POST .../step-discovery`."""
    id: str
    kind: JobKind
    subject: str                         # the draft or dataset id
    status: Literal["QUEUED", "RUNNING", "SUCCEEDED", "FAILED", "CANCELLED"]
    result: dict[str, Json] | None       # discover: {run_id, reused}; step_discovery:
    #                                      {learned_set}; null until SUCCEEDED
    problem: Problem | None              # the job.error of a FAILED job


class DraftInfo(Model):
    id: str
    name: str
    version: str
    base: AdapterRef | None
    created_at: str
    updated_at: str
    files: list[FileInfo]
    content_hash: str                    # of every file; a publish needs a passed validation
    last_validation: ValidationSummary | None   # of exactly this content
    problems: list[Problem]              # layout and fast checks (V-01 .. V-05, V-10 .. V-16)
    active_job: JobRef | None            # the validation job running now (AC-46)
    discovery: AppliedDiscovery | None   # a spec_version 1 copy's applied discovery (read only)


class CreateFeatureSpecDraft(Model):
    name: str
    version: str
    base: AdapterRef | None = None       # copy this published feature spec (name, version)
    adapter: AdapterRef | None = None    # a new spec's adapter (name, version of its fixture)


class FeatureSpecDraftInfo(Model):
    """A feature spec draft (separation spec 8.2)."""
    id: str
    name: str
    version: str
    base: AdapterRef | None              # the published feature spec it was copied from
    adapter: AdapterRef | None           # featurespec.yaml's adapter at fixture.json's version
    created_at: str
    updated_at: str
    files: list[FileInfo]
    content_hash: str
    last_validation: ValidationSummary | None
    problems: list[Problem]              # layout and fast checks, against the adapter
    active_job: JobRef | None


# --- Feature discovery (docs/DISCOVERY_SPEC_CHANGES.md) ----------------------------------------

SchemeType = Literal["adaptive", "blind", "insample"]
StopReason = Literal["SATURATED", "CAP", "EMPTY"]


class ModuleRef(Model):
    name: str
    version: str


class DiscoveryModuleInfo(Model):
    name: str
    version: str
    uses_profiles: bool                  # false: never sees profiles, so it may run blind
    artifact_kinds: list[str]
    params_schema: dict[str, Json]       # the JSON Schema subset the params form is built from
    defaults: dict[str, Json]
    description: str
    score_description: str               # what a candidate's score measures (at most 120 chars)
    certified_schemes: list[str]
    allowed_schemes: list[str]           # adaptive, blind unless uses_profiles, the certified


class StrengthSpec(Model):
    method: Literal["stability"] = "stability"
    b: int = 10                          # subsamples per step, 5 .. 50
    subsample: float = 0.5               # share of the consumed prefix, 0.3 .. 0.8
    threshold: float = 0.8               # STRONG at or above, 0.5 .. 1.0


class SchemeRequest(Model):
    type: SchemeType                     # insample is refused (calibration only)
    seed: int                            # 0 .. 2**31 - 1
    cap: float = 0.5                     # max consumed share of the units, 0.05 .. 0.8
    schedule: list[float] = [0.05, 0.1, 0.2, 0.4]       # cap appended if missing
    strength: StrengthSpec = StrengthSpec()
    saturation_tol: float = 0.05         # 0 .. 0.2
    redundancy_rho: float = 0.9          # drop above this |Spearman rho| (EC-08), 0.5 .. 1 (1: off)


class SelectKeys(Model):
    kind: Literal["keys"]
    keys: list[str]


class SelectTopN(Model):
    kind: Literal["top_n"]
    n: int
    include_weak: bool = False


class SelectAllStrong(Model):
    kind: Literal["all_strong"]
    include_weak: bool = False


Selection = Annotated[SelectKeys | SelectTopN | SelectAllStrong, Field(discriminator="kind")]


class DiscoveryRequest(Model):
    """A discovery run on a registered dataset (separation spec 6.4, 9.1). Ranges are checked
    by the data module (PARAMS_INVALID, every problem at once)."""
    dataset: str                         # a registered dataset's id
    module: str
    params: dict[str, Json] = {}         # merged over the module's defaults
    scheme: SchemeRequest
    max_candidates: int = 200            # 1 .. 2000
    max_seconds_per_call: float = 600.0
    name_prefix: str = "disc_"           # of the feature names the review previews
    sequence_field: str | None = None    # the unit field of the sequences; null: a stored
    #                                      adapter's counts unit_field


class CreateLearnedSet(Model):
    selection: Selection
    name_prefix: str = "disc_"


class AppliedDiscovery(Model):
    run: str | None
    applied_keys: list[str]
    stale: bool                          # V-13: the data contract changed since the run


class Consumption(Model):
    fraction: Real
    n_units: int
    steps: int
    stop: StopReason


class RunSummary(Model):
    run_id: str
    dataset_id: str | None               # the manifest's dataset id
    adapter: str
    module: ModuleRef
    stop: StopReason
    consumption: Consumption
    n_candidates: int
    n_strong: int
    created_at: str | None


class RunStep(Model):
    index: int
    fraction: Real
    n_units: int
    n_candidates: int
    n_strong: int


class CandidateRow(Model):
    """A candidate of a run; nothing in it comes from unconsumed units (I-7)."""
    key: str
    label: str
    status: Literal["STRONG", "WEAK", "DROPPED"]
    drop_reason: Literal["INVALID_ARTIFACT", "NON_FINITE", "CONSTANT", "REDUNDANT"] | None
    strength: Real | None                # null for a dropped candidate
    strength_by_step: list[Real | None]  # null for a step that did not find it
    first_step: int | None
    score: Real
    support: int
    feature_name_preview: str | None     # the feature name applying it gives (prefix disc_)


class RunDetail(Model):
    run_id: str
    dataset_id: str | None               # the manifest's dataset id
    adapter: str
    module: ModuleRef
    params: dict[str, Json]
    scheme: dict[str, Json]              # as recorded: blind runs one step of every unit
    sequence_field: str
    data: dict[str, Json]                # dataset_id, manifest_fingerprint, n_units,
    #                                      n_replicates
    consumption: Consumption
    steps: list[RunStep]
    candidates: list[CandidateRow]       # kept in final order, then dropped
    diagnostics: dict[str, Json]         # the module's, of the last step
    outcome_blind: bool


class FileContent(Model):
    path: str
    text: str


class WriteFile(Model):
    text: str


class StageInfo(Model):
    stage: Literal["spec", "logic", "build", "conformance"]
    status: Literal["OK", "FAILED", "SKIPPED"]
    duration_ms: int


class CheckInfo(Model):
    check: str                           # CF-01 .. CF-08
    passed: bool
    detail: str


class FeatureSummary(Model):
    name: str
    role: Literal["covariate", "hypothesis", "stratum"]
    kind: str
    n_columns: int
    dropped: dict[str, int] = {}         # learned features: units without a value, by reason


class DiscoveryOverlap(Model):
    """The fixture's units against the applied run's training units (BA-4)."""
    run: str
    n_overlap: int
    fraction: Real
    independent: bool                    # no unit of the fixture was used for discovery


class CatalogEntry(Model):
    name: str
    components: list[str]


class DatasetSummary(Model):
    n_units: int
    n_positions: int
    replicates: list[str]
    channels: list[str]
    features: list[FeatureSummary]
    catalog: list[CatalogEntry]
    discovery_overlap: DiscoveryOverlap | None = None


class ValidationReport(Model):
    content_hash: str
    ok: bool
    problems: list[Problem]
    warnings: list[Warning]
    stages: list[StageInfo]
    conformance: list[CheckInfo]
    dataset: DatasetSummary | None
    qc: QCInfo | None


class PreviewRequest(Model):
    feature: str
    n_units: int = Field(default=20, ge=1, le=200)


class PreviewUnit(Model):
    id: str
    fields: dict[str, Json]              # the unit fields the hooks see
    value: Json                          # as the hook returned it


class Distribution(Model):
    n_units: int
    n_missing: int
    levels_used: int | None              # flag and categorical features
    mean: Real | None                    # continuous features
    sd: Real | None


class FeaturePreview(Model):
    feature: str
    role: Literal["covariate", "hypothesis", "stratum"]
    kind: str
    n_columns: int
    units: list[PreviewUnit]
    distribution: Distribution
    warnings: list[Warning]


class EventJobStatus(Model):
    """`job.status`: on every status change of a builder job."""
    status: JobStatus


class EventStageFinished(Model):
    """`stage.finished`: after each validation stage (spec, logic, build, conformance) or
    discovery stage (check, build_data, run_id, step_0, step_1, ..., write, apply)."""
    stage: str
    status: Literal["OK", "FAILED", "SKIPPED"]
    duration_ms: int
    run_id: str | None = None            # discovery: run_id and apply
    fraction: Real | None = None         # discovery: step_<i>
    n_units: int | None = None           # discovery: build_data and step_<i>
    n_candidates: int | None = None      # discovery: step_<i>
    n_strong: int | None = None          # discovery: step_<i>


class EventCheckFinished(Model):
    """`check.finished`: after each conformance check."""
    check: str
    passed: bool


class EventJobError(Problem):
    """`job.error`: the job's Problem, sent before `job.status` FAILED."""


JOB_EVENTS: dict[str, type[Model]] = {"job.status": EventJobStatus,
                                      "stage.finished": EventStageFinished,
                                      "check.finished": EventCheckFinished,
                                      "job.error": EventJobError}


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


# --- Experiment planning (docs/PLANNING_SPEC_CHANGES.md) ---------------------------------------

class PresetInfo(Model):
    """A preset of the shape quantities (`data.plans.PRESETS`)."""
    name: str
    beta: Real
    depth_spread: float
    baseline: list[float] | None
    source: str                          # where the values come from
    placeholder: bool                    # True: a guess, not measured


class PlanHeader(Model):
    id: str
    preset: str | None = _optional()


class ScenarioFields(Model):
    n_units: int = _optional()
    n_bins: int = _optional()
    n_replicates: int = _optional()
    reads_per_library: float = _optional()
    depth_spread: float = _optional()
    beta: Real = _optional()             # "Infinity": multinomial
    prevalence: float = _optional()
    baseline: list[float] | None = _optional()
    n_folds: int = _optional()
    seed: int = _optional()


class QuestionFields(Model):
    effect: float = _optional()
    alpha: float = _optional()
    power_target: float = _optional()
    n_sim: int = _optional()             # only 0: the service does not simulate (v1)
    seed: int = _optional()


class PlanDesignSpace(Model):
    """Not `DesignSpace`, which requires channels that planning does not use."""
    replicates: list[int] = _optional()
    depth_multipliers: list[float] = _optional()


class PlanPrices(Model):
    """Not `Prices`, which requires per_channel prices that planning does not use."""
    per_library: float = _optional()
    per_million_reads: float = _optional()


class PlanRequestBody(Model):
    """The tables of a plan file (`python -m data.plan`) as JSON. A value left out reaches
    `data.plans.resolve`, which reports a missing required one, or one out of range, as
    PLAN_INVALID with its path; only a value of the wrong JSON type is REQUEST_INVALID."""
    plan: PlanHeader
    scenario: ScenarioFields
    question: QuestionFields
    design_space: PlanDesignSpace = _optional()
    prices: PlanPrices = _optional()


class PlanSummary(Model):
    """The plan_summary row of `data.export.plan_tables` (without plan_id), typed."""
    plan: str
    effect: Real
    effect_fold: Real
    alpha: Real
    power_target: Real
    power: Real
    mde: Real | None
    mde_fold: Real | None
    saturated_power: Real
    depth_can_reach_target: bool
    required_units: int | None
    n_units: int
    n_eff_max: Real
    s_unit: Real
    F: Real
    N: Real
    d: int
    K: int
    choice_status: str                   # FEASIBLE | INFEASIBLE
    choice_R: int
    choice_m: Real
    choice_cost: Real
    choice_power: Real
    confirmation_power: Real | None
    confirmation_ci_lo: Real | None
    confirmation_ci_hi: Real | None
    n_sim: int


class PlanDesign(Model):
    """A plan_designs row (without plan_id)."""
    R: int
    m: Real
    cost: Real
    power: Real
    reaches_target: bool
    chosen: bool


class PlanAssumption(Model):
    """A plan_assumptions row (without plan_id): the value as the table writes it."""
    name: str
    value: str
    source: str                          # user | preset:<name> | default | derived


class PlanResponse(Model):
    """The plan tables of `data.export.plan_tables`, typed: the summary, one row per design
    and one per assumption."""
    plan_id: str
    summary: PlanSummary
    designs: list[PlanDesign]
    assumptions: list[PlanAssumption]


# --- Feature specs and learned sets (separation spec) ------------------------------------------

class FeatureSpecRef(Model):
    name: str
    version: str | None                  # null: the latest


class FeatureSpecInfo(Model):
    """A feature spec: built-in preset, an embedded spec of a v1 stored adapter, or stored."""
    name: str
    version: str
    kind: str                            # builtin | embedded | stored
    description: str | None = None
    published_at: str | None = None      # a stored spec's
    adapter: str
    unit_contract: str | None
    definition_hash: str | None
    default: bool                        # the adapter's default feature spec
    param_defaults: dict[str, Json]
    analysis_defaults: dict[str, Json]
    catalog: list[HypothesisInfo]        # every entry it can offer


class LearnedFeatureInfo(Model):
    name: str
    label: str | None = None
    status: str | None = None
    score: float | None = None
    support: int | None = None
    strand: str | None = None


class LearnedSetInfo(Model):
    id: str
    adapter: str
    unit_contract: str
    scorer: str
    exclusion: Literal["MASK", "DROP"]
    consumption_key: str
    n_consumed: int
    outcome_blind: bool
    source: dict[str, Json]
    discovery: dict[str, Json]
    features: list[LearnedFeatureInfo]


class StepDiscoveryRequest(Model):
    share: float = Field(default=0.5, gt=0, lt=1)
    seed: int = 0
    max_patterns: int = Field(default=30, ge=1)
    min_support: int = Field(default=10, ge=1)


# --- Exploration and feature preview (separation spec 7.1, 7.5) ----------------------------------

class ColumnProfile(Model):
    name: str
    type: Literal["bool", "int", "float", "text", "json"]
    n_missing: int
    n_distinct: int
    numeric: dict[str, Real] | None      # min, q1, median, q3, max
    text_length: dict[str, Real] | None  # min, median, max
    values: list[ValueCount] | None      # every value with its count when n_distinct <= 50


class ValueCount(Model):
    value: Json
    count: int


class DatasetProfile(Model):
    """Outcome-blind (invariant I-2): no per-position counts, no outcome, no feature."""
    n_units: int
    n_groups: int
    units_per_group: dict[str, Real]     # min, median, max
    replicates: list[ReplicateInfo]
    channels: list[str]
    qc: QCInfo
    columns: list[ColumnProfile]


class UnitPage(Model):
    columns: list[UnitField]
    rows: list[list[Json]]
    offset: int
    limit: int
    total: int


class PreviewFeatures(Model):
    features: FeatureSelection | None = None


class FeatureInfo(Model):
    name: str
    source: str                          # the feature spec ("name version"), or a learned set id
    kind: str                            # the core kind
    n_columns: int
    allowed_roles: list[Literal["covariate", "hypothesis"]]
    n_missing: int                       # units with a missing value
    constant: bool


class FeaturesPreview(Model):
    """The features a selection builds; nothing in it depends on outcomes."""
    features_used: FeaturesUsed | None
    features: list[FeatureInfo]
    strata: list[str]
    catalog: list[HypothesisInfo]
    warnings: list[Warning]
