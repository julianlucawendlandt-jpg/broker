"""Layer 4: stored feature specs as the builder makes them (separation spec 8.2): drafts,
validation, preview, publishing, export and import.

A feature spec draft is a definition directory (featurespec.yaml, logic/*.star, fixture.json)
under `<FEATURESPEC_HOME>/.drafts/`, kept by `FeatureSpecDrafts` exactly as adapter drafts are
kept. Its fixture is not a folder: `fixture.json` names the adapter version whose own fixture
validates it. Validation resolves that adapter version, requires its unit contract to be the
one featurespec.yaml declares, checks references against the adapter's declarations, then
materializes the adapter's fixture with the draft selected and runs CF-06, the warnings and
every catalog entry through `specs.build`. Published versions are immutable (I-7).
"""
from __future__ import annotations

import contextlib
import importlib
import json
import os
import re
import secrets
import shutil
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from typing import Any

from .. import assemble, conformance, manifest, materialize, specs
from ..adapters import base as adapters
from ..adapters.build.drafts import Draft, DraftRepository, _renamed
from ..adapters.build.preview import (
    MAX_PREVIEW_UNITS,
    FeaturePreviewResult,
    PreviewUnit,
    _distribution,
    _plain,
)
from ..adapters.build.publish import (
    copy_published,
    read_zip,
    remove_published,
    write_draft,
    zip_dir,
)
from ..adapters.build.validate import (
    CheckResult,
    StageResult,
    ValidationResult,
    summary_of,
    warnings_of,
)
from ..adapters.load.adapter import load_module
from ..adapters.utils import spec as s
from ..adapters.utils.definition import (
    FEATURESPEC_FILE,
    FEATURESPEC_TOP_LEVEL,
    FIXTURE_FILE,
    LOGIC_DIR,
    layout_problems,
    read_definition,
    tree_hash,
)
from ..adapters.utils.errors import DraftNotValidated, FeatureSpecExists, SpecError
from ..contracts import BuildResult, DataError, FeatureSelection, Manifest, UnknownAdapter
from . import base as fbase
from .load import FeatureSpecRepository, StoredFeatureSpec

EDITABLE = re.compile(r"(featurespec\.yaml|fixture\.json|logic/[A-Za-z0-9_][A-Za-z0-9_.-]*"
                      r"\.star)\Z")
STAGES = ("spec", "logic", "build", "conformance")
CHECKS = ("CF-06",)
Event = Callable[[str, Mapping[str, Any]], None]
TEMPLATE = """\
# A feature spec: the features, strata and catalog of hypotheses of one adapter's units.
# logic/*.star files hold per-unit feature logic; fixture.json names the adapter version whose
# fixture validates this spec.
spec_version: 1
name: {name}
version: {version}
description: Describe the features.
adapter:
  name: {adapter}
  unit_contract: {contract}

analysis_defaults:
  baseline_covariates: [position]

features:
  - name: position
    role: covariate
    source: {{position_index: {{}}}}
    encode: {{categorical: {{}}}}
    doc: The position.

catalog: []
"""


def fixture_text(adapter_version: str) -> str:
    return json.dumps({"adapter_version": adapter_version}, indent=1) + "\n"


# --- The adapter a draft names -------------------------------------------------------------------

def read_fixture(root: str) -> str:
    """The adapter version fixture.json names; SpecError if it is not {"adapter_version"}."""
    try:
        with open(os.path.join(root, FIXTURE_FILE), encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        raise SpecError([f"missing {FIXTURE_FILE}"]) from None
    except (ValueError, UnicodeDecodeError) as err:
        raise SpecError([f"{FIXTURE_FILE}: not JSON: {err}"]) from None
    version = data.get("adapter_version") if isinstance(data, dict) else None
    if not (isinstance(data, dict) and set(data) == {"adapter_version"}
            and isinstance(version, str) and s.VERSION.match(version)):
        raise SpecError([f'{FIXTURE_FILE}: must be {{"adapter_version": "X.Y.Z"}}'])
    return version


def adapter_of(root: str) -> Any:
    """The adapter version a draft is validated against: featurespec.yaml's adapter name at
    the version fixture.json names, whose unit contract must be the declared one. SpecError
    otherwise."""
    with open(os.path.join(root, FEATURESPEC_FILE), encoding="utf-8") as fh:
        data = s.load_yaml(fh.read())
    ref = data.get("adapter") if isinstance(data, dict) else None
    name = ref.get("name") if isinstance(ref, dict) else None
    if not isinstance(name, str):
        raise SpecError(["adapter.name: missing"])
    version = read_fixture(root)
    try:
        adapter = adapters.get(name, version)
    except UnknownAdapter as err:
        raise SpecError([(f"{FIXTURE_FILE}: adapter {name} {version} is not available: "
                         f"{err}")]) from None
    contract = adapters.unit_contract(adapter)
    if ref.get("unit_contract") != contract:
        raise SpecError([(f"adapter.unit_contract: {ref.get('unit_contract')!r} is not the unit "
                         f"contract of {name} {version} ({contract})")])
    return adapter


def load_draft(root: str, *, name: str | None = None,
               version: str | None = None) -> tuple[Any, StoredFeatureSpec]:
    """(adapter, StoredFeatureSpec) of a draft directory: layout and fast checks (V-01 ..
    V-05, references against the adapter) and the draft's (name, version) when given;
    SpecError otherwise. The logic is not loaded."""
    definition = read_definition(root)
    if not definition.is_featurespec:
        raise SpecError([f"missing {FEATURESPEC_FILE}"])
    adapter = adapter_of(root)
    spec = StoredFeatureSpec.from_definition(definition, adapter=adapter)
    want = (name or spec.name, version or spec.version)
    if (spec.name, spec.version) != want:
        raise SpecError([(f"featurespec.yaml declares {spec.name} {spec.version}, the draft is "
                         f"{want[0]} {want[1]}")])
    return adapter, spec


def fast_problems(root: str, name: str, version: str) -> list[str]:
    """The layout problems and the fast checks of a feature spec draft (empty if none)."""
    problems = layout_problems(root)
    if problems:
        return problems
    try:
        load_draft(root, name=name, version=version)
    except UnicodeDecodeError:
        return [f"{FEATURESPEC_FILE} is not UTF-8 text"]
    except SpecError as err:
        return list(err.problems)
    except DataError as err:
        return [str(err)]
    return []


# --- Drafts ----------------------------------------------------------------------------------------

class FeatureSpecDrafts(DraftRepository):
    """The feature spec drafts under `<home>/.drafts/`."""
    spec_file = FEATURESPEC_FILE
    editable = EDITABLE
    kind = "feature spec"

    def __init__(self, home: str):
        super().__init__(home, reserved=())

    def problems_of(self, root: str, meta: Mapping[str, Any]) -> list[str]:
        return fast_problems(root, meta["name"], meta["version"])

    def applied_of(self, root: str, problems: Sequence[str]) -> Mapping | None:
        return None

    def _editable_names(self) -> str:
        return f"{FEATURESPEC_FILE}, {FIXTURE_FILE} and {LOGIC_DIR}/<name>.star"

    def _check_free(self, name: str, version: str, store: Any) -> None:
        problems = []
        if not (isinstance(name, str) and s.NAME.match(name)):
            problems.append(f"name {name!r} does not match {s.NAME.pattern}")
        if not (isinstance(version, str) and s.VERSION.match(version)):
            problems.append(f"version {version!r} is not X.Y.Z")
        if problems:
            raise SpecError(problems)
        if any(r.version == version for r in store.versions(name)):
            raise FeatureSpecExists(name, version)

    def create(self, name: str, version: str,  # type: ignore[override]
               base: tuple[str, str] | None = None, *, store: FeatureSpecRepository,
               adapter: tuple[str, str] | None = None) -> Draft:
        """A new draft: a copy of the published feature spec `base` (featurespec.yaml's name
        and version rewritten), or the template for the adapter (name, version), its unit
        contract filled in. SpecError for a malformed name or version, or neither base nor
        adapter; FeatureSpecExists for a published (name, version); UnknownAdapter."""
        self._check_free(name, version, store)
        if base is None and adapter is None:
            raise SpecError([("a new feature spec names its adapter (name and version) or a "
                             "published feature spec to copy")])
        source = None if base is None else store.open(*base)
        with self.lock, self.staging() as tmp:
            draft_id = secrets.token_hex(8)
            folder = os.path.join(tmp, "draft")
            if source is None:
                found = adapters.get(*adapter)
                os.makedirs(folder)
                text = TEMPLATE.format(name=name, version=version, adapter=found.name,
                                       contract=adapters.unit_contract(found))
                with open(os.path.join(folder, FIXTURE_FILE), "w", encoding="utf-8",
                          newline="\n") as fh:
                    fh.write(fixture_text(str(found.version)))
                meta = [found.name, str(found.version)]
            else:
                shutil.copytree(source.root, folder,
                                ignore=lambda d, names: ["DEFINITION_HASH"]
                                if d == source.root else [])
                text = _renamed(source.spec_text, name, version)
                meta = [s.load_yaml(source.spec_text)["adapter"]["name"], read_fixture(folder)]
            with open(os.path.join(folder, FEATURESPEC_FILE), "w", encoding="utf-8",
                      newline="\n") as fh:
                fh.write(text)
            return self._adopt(folder, draft_id, name, version, base, adapter=meta)

    def replace_fixture(self, draft_id: str, files: Sequence[tuple[str, bytes]]) -> Draft:
        raise SpecError([(f"a feature spec's fixture is {FIXTURE_FILE}, naming an adapter "
                         "version; write that file instead")])


# --- Validation ----------------------------------------------------------------------------------

def fixture_of(adapter: Any) -> Callable[[str], str]:
    """The adapter's `conformance_fixture(folder) -> manifest path`: a stored adapter's own,
    else its module's."""
    found = getattr(adapter, "conformance_fixture", None)
    if found is not None:
        return found
    return importlib.import_module(type(adapter).__module__).conformance_fixture


@contextlib.contextmanager
def serve(adapter: Any, spec: StoredFeatureSpec) -> Iterator[None]:
    """Within the block, `spec` is the default feature spec of the adapter's datasets and is
    served by its name."""
    with fbase.default_override(adapter.name, spec):
        yield


def build_fixture(adapter: Any, spec: StoredFeatureSpec, work: str
                  ) -> tuple[Manifest, BuildResult]:
    """(manifest, BuildResult) of the adapter's fixture built with the feature spec; every
    catalog entry also becomes AnalysisSpecs with the merged analysis defaults."""
    with serve(adapter, spec):
        m = manifest.load(fixture_of(adapter)(os.path.join(work, "fixture")))
        result = assemble.build(m, FeatureSelection(spec=spec.name, version=spec.version))
        specs.build(result.dataset, result.catalog, materialize.defaults(adapter, spec),
                    m.analysis)
    return m, result


class _Declared:
    """What `warnings_of` reads of a spec: the feature spec's features, the adapter's drop
    reasons."""

    def __init__(self, spec: StoredFeatureSpec, adapter: Any):
        self.features = spec.spec.features
        decl = getattr(adapter, "spec", None)
        self.declared_reasons = getattr(decl, "declared_reasons", ())


def warnings_for(adapter: Any, spec: StoredFeatureSpec, build: BuildResult) -> list:
    """The warnings of a feature spec's fixture build (the adapter's fixture is the adapter's
    concern: FIXTURE_TOO_SMALL is left out)."""
    return [w for w in warnings_of(_Declared(spec, adapter), build,
                                   materialize.defaults(adapter, spec))
            if w.code != "FIXTURE_TOO_SMALL"]


def validate(draft_dir: str, *, name: str | None = None, version: str | None = None,
             on_event: Event | None = None) -> ValidationResult:
    """Validate a copy of a feature spec draft: spec (fast checks against the adapter), logic
    (V-06, V-07), build (the adapter's fixture with this spec), conformance (CF-06). Events
    and result as `adapters.build.validate.validate`."""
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
            state["adapter"], state["spec"] = load_draft(snapshot, name=name, version=version)

        def logic_stage() -> None:
            adapter, spec = state["adapter"], state["spec"]
            if spec.spec.logic_files:
                load_module(spec.definition, {**adapter.param_defaults, **spec.param_defaults})

        def build_stage() -> None:
            state["build"] = build_fixture(state["adapter"], state["spec"], work)[1]

        def conformance_stage() -> bool:
            adapter, spec = state["adapter"], state["spec"]
            with serve(adapter, spec):
                for cid in CHECKS:
                    try:
                        failures = conformance.CHECKS[cid](fixture_of(adapter),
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
        warnings = (warnings_for(state["adapter"], state["spec"], build)
                    if build is not None else [])
        ok = not errors and all(c.passed for c in checks)
        return ValidationResult(content_hash=content_hash, ok=ok, errors=tuple(errors),
                                warnings=tuple(warnings), stages=tuple(stages),
                                conformance=tuple(checks),
                                dataset=None if build is None else summary_of(build),
                                qc=None if build is None else build.qc)


# --- Preview -------------------------------------------------------------------------------------

def preview_feature(draft_dir: str, feature: str, n_units: int,
                    data: Manifest | None = None) -> FeaturePreviewResult:
    """A feature's values for the first n_units kept units (1 .. 200), its distribution over
    all of them and its warnings: on the adapter's fixture, or on `data` (a registered
    dataset's manifest). SpecError for an unknown feature or one not built with these
    params; the build's own error if it fails."""
    if not 1 <= n_units <= MAX_PREVIEW_UNITS:
        raise SpecError([f"n_units {n_units} is outside 1 .. {MAX_PREVIEW_UNITS}"])
    adapter, spec = load_draft(draft_dir)
    names = [f.name for f in spec.spec.features]
    if feature not in names:
        raise SpecError([f"unknown feature {feature!r}; features: " + ", ".join(names)])
    decl = spec.spec.feature(feature)
    with tempfile.TemporaryDirectory(prefix="preview-") as work, serve(adapter, spec):
        m = data if data is not None else manifest.load(
            fixture_of(adapter)(os.path.join(work, "fixture")))
        selection = FeatureSelection(spec=spec.name, version=spec.version)
        loaded = assemble.load(m)
        build = materialize.build(loaded, selection)
        params = materialize.feature_params(spec, m, selection, adapter)
        kept = {u.id for u in build.dataset.units}
        records = [r for r in loaded.records if r.id in kept]
        values = spec.feature_values(records, {**loaded.params, **params}, feature)
    if values is None:
        raise SpecError([(f"feature {feature!r} is not built with these params "
                         f"(when: {s.to_data(decl.when)})")])
    ds = build.dataset
    if decl.role == "stratum":
        import numpy as np
        kind = "CATEGORICAL"
        n_columns = int(max((int(np.max(v, initial=-1)) for v in ds.strata[feature]),
                            default=-1)) + 1
    else:
        built = ds.feature(feature)
        kind, n_columns = built.kind, built.n_columns
    units = tuple(PreviewUnit(id=r.id, fields=dict(r.meta), value=_plain(v))
                  for r, v in zip(records[:n_units], values[:n_units], strict=True))
    warnings = tuple(w for w in warnings_for(adapter, spec, build) if w.feature == feature)
    return FeaturePreviewResult(feature=feature, role=decl.role, kind=kind,
                                n_columns=n_columns, units=units,
                                distribution=_distribution(decl, values), warnings=warnings)


# --- Publishing, deleting, export, import ---------------------------------------------------------

def publish(draft_dir: str, home: str, name: str, version: str) -> Any:
    """Publish the feature spec in `draft_dir` as (name, version) under `home`. SpecError if
    its fast checks fail or featurespec.yaml names another (name, version);
    FeatureSpecExists if that version is published."""
    load_draft(draft_dir, name=name, version=version)
    repo = FeatureSpecRepository(home)
    copy_published(read_definition(draft_dir), repo.home, name, version, FeatureSpecExists)
    return repo.ref(name, version)


def publish_draft(drafts: FeatureSpecDrafts, draft_id: str, home: str) -> Any:
    """Publish a draft as its (name, version); DraftNotValidated unless its last validation
    passed for exactly its current content."""
    with drafts.lock:
        draft = drafts.get(draft_id)
        last = draft.last_validation
        if last is None or not last["ok"] or last["content_hash"] != draft.content_hash:
            why = ("it was never validated" if last is None else
                   "its last validation failed" if not last["ok"] else
                   "it changed after its last validation")
            raise DraftNotValidated(f"draft {draft_id} cannot be published: {why}")
        return publish(drafts.path(draft_id), home, draft.name, draft.version)


def delete(home: str, name: str, version: str) -> None:
    """Remove a published version; UnknownFeatureSpec if it is not listed. Callers check that
    nothing uses it."""
    remove_published(FeatureSpecRepository(home), name, version)


def export_zip(home: str, name: str, version: str) -> bytes:
    """A zip of the published directory (DEFINITION_HASH included), entries sorted."""
    return zip_dir(FeatureSpecRepository(home).open(name, version).root)


def import_zip(data: bytes, drafts: FeatureSpecDrafts) -> Draft:
    """A new draft from an exported zip (never a published version), named by its
    featurespec.yaml; SpecError, with nothing written, as `adapters.build.publish.import_zip`."""
    files, name, version = read_zip(data, FEATURESPEC_TOP_LEVEL, FEATURESPEC_FILE)
    by_name = dict(files)
    adapter = s.load_yaml(by_name[FEATURESPEC_FILE].decode("utf-8")).get("adapter")
    meta = None
    if isinstance(adapter, dict) and FIXTURE_FILE in by_name:
        with contextlib.suppress(ValueError, UnicodeDecodeError, AttributeError):
            meta = [adapter.get("name"),
                    json.loads(by_name[FIXTURE_FILE].decode("utf-8")).get("adapter_version")]
    return write_draft(drafts, files, name, version, adapter=meta)

