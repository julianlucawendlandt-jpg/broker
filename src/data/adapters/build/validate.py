"""Full validation of a draft (section 9): the fast checks again, then the logic (V-06, V-07),
the fixture build (V-08), conformance (V-09) and the warnings (section 9.2).

`validate` works on a copy of the draft and reports the hash of exactly what it checked, so a
publish can require that the draft still has that content. The draft is loaded through `load`
as a published definition is later and served to the registry by `base.override`, so the
fixture build and the conformance checks run it exactly as a dataset would. A spec_version 2
adapter declares no features: it is built with `features.base.LoaderOnlySpec` (the position as
its one covariate), so the checks judge loading alone. Every stage runs in the calling
process; the service calls `validate` in a worker (`service.jobs`).
"""
from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from ... import assemble, conformance, featurekit, manifest, materialize, specs
from ...contracts import BuildResult, QCReport
from ...features import base as fbase
from ...features.load import EmbeddedFeatureSpec
from .. import base
from ..load.adapter import SpecAdapter, load_module
from ..utils import spec as s
from ..utils.definition import read_definition, tree_hash
from ..utils.errors import SpecError

STAGES = ("spec", "logic", "build", "conformance")
LOW_SUPPORT = (0.01, 0.99)
SPARSE = 0.5                      # LEARNED_FEATURE_SPARSE above this share of units without value
LARGE_DESIGN_BYTES = 2 * 2 ** 30
DENSE_LIMIT = 5_000_000           # FEATURE_EQUALS_BASELINE is skipped for larger designs
Event = Callable[[str, Mapping[str, Any]], None]      # (event type, data)


@dataclass(frozen=True)
class StageResult:
    stage: str
    status: str                     # OK | FAILED | SKIPPED
    duration_ms: int


@dataclass(frozen=True)
class CheckResult:
    check: str                      # CF-01 .. CF-08
    passed: bool
    detail: str


@dataclass(frozen=True)
class AdapterWarning:
    code: str
    message: str
    feature: str | None = None


@dataclass(frozen=True)
class FeatureSummary:
    name: str
    role: str                       # covariate | hypothesis | stratum
    kind: str                       # the core Feature kind; CATEGORICAL for a stratum
    n_columns: int
    dropped: Mapping[str, int] = field(default_factory=dict)   # learned: reason -> units


@dataclass(frozen=True)
class DatasetSummary:
    n_units: int
    n_positions: int
    replicates: tuple[str, ...]
    channels: tuple[str, ...]
    features: tuple[FeatureSummary, ...]
    catalog: tuple[tuple[str, tuple[str, ...]], ...]      # (name, components)
    discovery_overlap: Mapping[str, Any] | None = None    # SpecAdapter.discovery_overlap


@dataclass(frozen=True)
class ValidationResult:
    content_hash: str               # utils.definition.tree_hash of what was validated
    ok: bool
    errors: tuple[Exception, ...]   # the exception that failed each failed stage
    warnings: tuple[AdapterWarning, ...]
    stages: tuple[StageResult, ...]
    conformance: tuple[CheckResult, ...]
    dataset: DatasetSummary | None
    qc: QCReport | None


# --- Warnings (section 9.2) --------------------------------------------------------------------

def _dense(feature: Any) -> np.ndarray:
    """The design columns of a core Feature, stacked over units and positions."""
    eye = np.eye(feature.n_columns)
    columns = [np.concatenate(featurekit.linear_effect(feature, e)) for e in eye]
    return np.stack(columns, axis=1) if columns else np.zeros((0, 0))


def _flag_set(feature: Any) -> np.ndarray:
    """Per unit: whether a flag feature is set at any position."""
    if feature.kind == "BINARY":
        return np.array([bool(np.any(np.asarray(v) != 0)) for v in feature.values])
    return np.array([bool(np.any(np.asarray(v) >= 0)) for v in feature.values])


def warnings_of(spec: s.AdapterSpec, build: BuildResult,
                analysis_defaults: Mapping[str, Any]) -> list[AdapterWarning]:
    """The warnings of section 9.2 (but ADAPTER_VERSION_NOT_PINNED, a dataset warning) for a
    build of the adapter on its fixture."""
    ds, out = build.dataset, []
    features = {**ds.covariates, **ds.hypotheses}
    n_units = len(ds.units)
    for name, f in features.items():
        rows = [np.asarray(v).reshape(len(v), -1) for v in f.values]
        if rows and all((r == r[:1]).all() for r in rows):
            out.append(AdapterWarning("FEATURE_CONSTANT_WITHIN_UNITS", f"feature {name} is the "
                                      "same at every position of every unit; it cancels in the "
                                      "model", name))
    baseline = [features[n] for n in analysis_defaults.get("baseline_covariates", ())
                if n in features]
    n_rows = sum(int(u.length) for u in ds.units)
    width = sum(b.n_columns for b in baseline)
    if baseline and n_rows * width <= DENSE_LIMIT:
        xb = np.concatenate([_dense(b) for b in baseline], axis=1)
        rank = np.linalg.matrix_rank(xb)
        for name, f in ds.hypotheses.items():
            if n_rows * (width + f.n_columns) > DENSE_LIMIT:
                continue
            if np.linalg.matrix_rank(np.concatenate([xb, _dense(f)], axis=1)) == rank:
                out.append(AdapterWarning("FEATURE_EQUALS_BASELINE", f"hypothesis {name} adds "
                                          "no column pattern beyond the baseline covariates",
                                          name))
    flags = [d.name for d in spec.features if isinstance(d.encode, s.Flag)]
    for name in flags:
        if name in features and n_units:
            share = float(_flag_set(features[name]).mean())
            if not LOW_SUPPORT[0] <= share <= LOW_SUPPORT[1]:
                out.append(AdapterWarning("LOW_SUPPORT", f"flag {name} is set in {share:.1%} of "
                                          "the units", name))
    sizes: dict[str, int] = {}
    for u in ds.units:
        sizes[u.group] = sizes.get(u.group, 0) + 1
    singletons = sum(1 for n in sizes.values() if n == 1)
    if singletons > len(sizes) / 2:
        out.append(AdapterWarning("SINGLETON_GROUPS", f"{singletons} of {len(sizes)} groups "
                                  "hold a single unit"))
    n_positions = max((int(u.length) for u in ds.units), default=0)
    for h in build.catalog:
        size = n_units * n_positions * sum(ds.feature(c).n_columns for c in h.components) * 8
        if size > LARGE_DESIGN_BYTES:
            out.append(AdapterWarning("LARGE_DESIGN", f"hypothesis {h.name}: the design takes "
                                      f"about {size / 2 ** 30:.1f} GB"))
    independent = [r for r in ds.replicates if r.kind == "INDEPENDENT"]
    seen = {d.reason for d in build.qc.drops}
    missing = [r for r in spec.declared_reasons if r not in seen]
    if len(independent) < 2 or missing:
        why = []
        if len(independent) < 2:
            why.append(f"{len(independent)} independent replicate(s)")
        if missing:
            why.append(f"no unit dropped as {', '.join(missing)}")
        out.append(AdapterWarning("FIXTURE_TOO_SMALL", "the fixture has " + " and "
                                  .join(why)))
    for d in spec.features:                     # discovery spec 5.4 and CF-09
        if isinstance(d.source, s.Learned) and d.name in ds.hypotheses and n_units:
            share = float(np.mean(ds.hypotheses[d.name].missing))
            if share == 1:
                out.append(AdapterWarning("FIXTURE_ALL_DROPPED", f"learned feature {d.name} has "
                                          "no value for any fixture unit; the preview is "
                                          "empty", d.name))
            elif share > SPARSE:
                out.append(AdapterWarning("LEARNED_FEATURE_SPARSE", f"learned feature {d.name} "
                                          f"has no value for {share:.1%} of the units", d.name))
    return out


def summary_of(build: BuildResult, adapter: SpecAdapter | None = None) -> DatasetSummary:
    """The dataset summary of a build; with the adapter that built it, also the units without
    a value per learned feature and the overlap with the applied discovery run (BA-4)."""
    ds = build.dataset
    ids = [u.id for u in ds.units]
    dropped = {} if adapter is None else adapter.learned_dropped(
        ids, {d.name: ds.hypotheses[d.name].missing for d in adapter.spec.features
              if isinstance(d.source, s.Learned) and d.name in ds.hypotheses})
    feats = [FeatureSummary(n, role, f.kind, f.n_columns, dropped.get(n, {}))
             for role, group in (("covariate", ds.covariates), ("hypothesis", ds.hypotheses))
             for n, f in group.items()]
    feats += [FeatureSummary(n, "stratum", "CATEGORICAL", int(max(
        (int(np.max(v, initial=-1)) for v in values), default=-1)) + 1)
        for n, values in ds.strata.items()]
    return DatasetSummary(n_units=len(ds.units),
                          n_positions=max((int(u.length) for u in ds.units), default=0),
                          replicates=tuple(r.id for r in ds.replicates),
                          channels=tuple(ds.channels), features=tuple(feats),
                          catalog=tuple((h.name, tuple(h.components)) for h in build.catalog),
                          discovery_overlap=None if adapter is None else
                          adapter.discovery_overlap(ids))


# --- Validation --------------------------------------------------------------------------------

def validation_spec(adapter: SpecAdapter) -> Any:
    """The feature spec a draft is built with: its embedded one (spec_version 1), else the
    LoaderOnlySpec."""
    if adapter.spec.spec_version == 1:
        return EmbeddedFeatureSpec(adapter)
    return fbase.LoaderOnlySpec(adapter)


@contextlib.contextmanager
def serve(adapter: SpecAdapter) -> Iterator[SpecAdapter]:
    """Within the block the registry serves the draft's adapter, built with
    `validation_spec`."""
    with base.override(adapter), fbase.default_override(adapter.name,
                                                        validation_spec(adapter)):
        yield adapter


def analysis_defaults(adapter: SpecAdapter) -> dict[str, Any]:
    """The merged analysis defaults of a stored adapter draft: its own and its validation
    spec's (separation spec 7.2)."""
    return materialize.defaults(adapter, validation_spec(adapter))


def load_draft(root: str, *, name: str | None = None, version: str | None = None,
               reserved: Sequence[str] = ()) -> SpecAdapter:
    """The SpecAdapter of a draft directory: layout and fast checks (V-01 .. V-05), and the
    draft's (name, version) when given; SpecError otherwise. The logic is not loaded."""
    adapter = SpecAdapter.from_definition(read_definition(root), reserved=reserved)
    want = (name or adapter.name, version or adapter.version)
    if (adapter.name, adapter.version) != want:
        raise SpecError([f"adapter.yaml declares {adapter.name} {adapter.version}, the draft is "
                         f"{want[0]} {want[1]}"])
    return adapter


def build_fixture(adapter: SpecAdapter) -> tuple[Any, BuildResult]:
    """(manifest, BuildResult) of the adapter's fixture, the adapter served by the registry;
    also turns every catalog entry into AnalysisSpecs with the merged analysis_defaults
    (InvalidSpec for a bad default)."""
    with serve(adapter):
        m = manifest.load(adapter.definition.fixture_manifest)
        result = assemble.build(m)
        specs.build(result.dataset, result.catalog, analysis_defaults(adapter), m.analysis)
    return m, result


def validate(draft_dir: str, *, name: str | None = None, version: str | None = None,
             reserved: Sequence[str] = (), on_event: Event | None = None) -> ValidationResult:
    """Validate a copy of the draft. A stage runs only if no earlier one raised; `on_event`
    receives ("stage.finished", {stage, status, duration_ms}) and ("check.finished", {check,
    passed}) as they happen. ok: every stage and conformance check passed."""
    emit = on_event or (lambda kind, data: None)
    with tempfile.TemporaryDirectory(prefix="validate-") as work:
        snapshot = os.path.join(work, "definition")
        shutil.copytree(draft_dir, snapshot)
        content_hash = tree_hash(snapshot)
        errors: list[Exception] = []
        stages: list[StageResult] = []
        checks: list[CheckResult] = []
        state: dict[str, Any] = {}

        def spec_stage() -> None:
            state["adapter"] = load_draft(snapshot, name=name, version=version,
                                          reserved=reserved)

        def logic_stage() -> None:
            adapter = state["adapter"]
            load_module(adapter.definition, adapter.param_defaults)

        def build_stage() -> None:
            state["build"] = build_fixture(state["adapter"])[1]

        def conformance_stage() -> bool:
            adapter = state["adapter"]
            with serve(adapter):
                for cid, check in conformance.CHECKS.items():
                    try:
                        failures = check(adapter.conformance_fixture,
                                         os.path.join(work, cid.lower()))
                    except Exception as err:      # noqa: BLE001 - a crash fails the check
                        failures = [f"{type(err).__name__}: {err}"]
                    checks.append(CheckResult(cid, not failures, "; ".join(failures)))
                    emit("check.finished", {"check": cid, "passed": not failures})
            return all(c.passed for c in checks)

        for stage, run in zip(STAGES, (spec_stage, logic_stage, build_stage, conformance_stage),
                              strict=True):
            if errors:
                stages.append(StageResult(stage, "SKIPPED", 0))
            else:
                start = time.perf_counter()
                try:
                    status = "FAILED" if run() is False else "OK"
                except Exception as err:          # noqa: BLE001 - reported, never raised
                    errors.append(err)
                    status = "FAILED"
                stages.append(StageResult(stage, status,
                                          int((time.perf_counter() - start) * 1000)))
            emit("stage.finished", {"stage": stage, "status": stages[-1].status,
                                    "duration_ms": stages[-1].duration_ms})
        build = state.get("build")
        adapter = state.get("adapter")
        warnings = (warnings_of(adapter.spec, build, analysis_defaults(adapter))
                    if build is not None else [])
        ok = not errors and all(c.passed for c in checks)
        return ValidationResult(content_hash=content_hash, ok=ok, errors=tuple(errors),
                                warnings=tuple(warnings), stages=tuple(stages),
                                conformance=tuple(checks),
                                dataset=None if build is None else summary_of(build, adapter),
                                qc=None if build is None else build.qc)
