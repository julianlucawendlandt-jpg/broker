"""Service: the contract (CT-01, CT-02). CT-03 is in test_data_boundary.py."""
from __future__ import annotations

import inspect
import json
import os
import re
import typing

import planning_snapshots
import pytest

from core import planner, verdict
from data import plans
from service import models as m
from service.app import API_PREFIX, create_app
from service.openapi import schema_text

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONTRACT = os.path.join(ROOT, "frontend", "openapi.json")

# Section 6 of the API spec: (method, path) -> (success status, response schema or media type).
ENDPOINTS = {
    ("get", "/health"): ("200", "Health"),
    ("get", "/adapters"): ("200", "[StoredAdapterInfo]"),
    ("get", "/adapters/{name}"): ("200", "StoredAdapterInfo"),
    ("post", "/datasets"): ("201", "Dataset"),
    ("post", "/datasets/upload"): ("201", "Dataset"),
    ("get", "/datasets"): ("200", "[Dataset]"),
    ("get", "/datasets/{dataset_id}"): ("200", "Dataset"),
    ("delete", "/datasets/{dataset_id}"): ("204", None),
    ("post", "/datasets/{dataset_id}/preview"): ("200", "SpecPreview"),
    ("post", "/runs"): ("202", "Run"),
    ("get", "/runs"): ("200", "[Run]"),
    ("get", "/runs/{run_id}"): ("200", "Run"),
    ("get", "/runs/{run_id}/events"): ("200", "text/event-stream"),
    ("post", "/runs/{run_id}/cancel"): ("200", "Run"),
    ("get", "/runs/{run_id}/verdicts"): ("200", "[Verdict]"),
    ("get", "/runs/{run_id}/tables"): ("200", "[TableInfo]"),
    ("get", "/runs/{run_id}/tables/{name}"): ("200", "TablePage"),
    ("get", "/runs/{run_id}/tables/{name}.tsv"): ("200", "text/tab-separated-values"),
    ("get", "/runs/{run_id}/record"): ("200", "object"),
    # adapter builder spec section 8.2 (docs/ADAPTER_BUILDER_SPEC_CHANGES.md)
    ("post", "/adapter-drafts"): ("201", "DraftInfo"),
    ("get", "/adapter-drafts"): ("200", "[DraftInfo]"),
    ("get", "/adapter-drafts/{draft_id}"): ("200", "DraftInfo"),
    ("patch", "/adapter-drafts/{draft_id}"): ("200", "DraftInfo"),
    ("delete", "/adapter-drafts/{draft_id}"): ("204", None),
    ("get", "/adapter-drafts/{draft_id}/files/{path}"): ("200", "FileContent"),
    ("put", "/adapter-drafts/{draft_id}/files/{path}"): ("200", "DraftInfo"),
    ("delete", "/adapter-drafts/{draft_id}/files/{path}"): ("200", "DraftInfo"),
    ("post", "/adapter-drafts/{draft_id}/fixture"): ("200", "DraftInfo"),
    ("post", "/adapter-drafts/{draft_id}/validate"): ("202", "JobRef"),
    ("get", "/adapter-drafts/{draft_id}/validation"): ("200", "ValidationReport"),
    ("post", "/adapter-drafts/{draft_id}/preview"): ("200", "FeaturePreview"),
    ("post", "/adapter-drafts/{draft_id}/publish"): ("201", "StoredAdapterInfo"),
    ("get", "/jobs/{job_id}/events"): ("200", "text/event-stream"),
    ("get", "/adapters/{name}/versions"): ("200", "[StoredAdapterInfo]"),
    ("get", "/adapters/{name}/{version}/export"): ("200", "application/zip"),
    ("post", "/adapters/import"): ("201", "DraftInfo"),
    ("delete", "/adapters/{name}/{version}"): ("204", None),
    # feature discovery (docs/DISCOVERY_SPEC_CHANGES.md), on datasets since the separation
    ("get", "/discovery/modules"): ("200", "[DiscoveryModuleInfo]"),
    # experiment planning (docs/PLANNING_SPEC_CHANGES.md)
    ("get", "/plan-presets"): ("200", "[PresetInfo]"),
    ("post", "/plans"): ("200", "PlanResponse"),
    # persistent storage and snapshots (docs/STORAGE.md)
    ("post", "/snapshots"): ("201", "Snapshot"),
    ("get", "/snapshots"): ("200", "[Snapshot]"),
    ("get", "/snapshots/{snapshot_id}"): ("200", "Snapshot"),
    ("delete", "/snapshots/{snapshot_id}"): ("204", None),
    ("post", "/snapshots/{snapshot_id}/commit"): ("200", "Snapshot"),
    ("get", "/snapshots/{snapshot_id}/files"): ("200", "[SnapshotFile]"),
    ("put", "/snapshots/{snapshot_id}/files/{relpath}"): ("200", "SnapshotFile"),
    ("delete", "/snapshots/{snapshot_id}/files/{relpath}"): ("204", None),
    ("get", "/snapshots/{snapshot_id}/files/{relpath}"): ("200", "application/octet-stream"),
    ("post", "/sources"): ("201", "Source"),
    ("get", "/sources"): ("200", "[Source]"),
    ("get", "/sources/{source_id}"): ("200", "Source"),
    ("patch", "/sources/{source_id}"): ("200", "Source"),
    ("delete", "/sources/{source_id}"): ("204", None),
    ("post", "/sources/{source_id}/pulls"): ("202", "Pull"),
    ("get", "/sources/{source_id}/pulls"): ("200", "[Pull]"),
    ("get", "/pulls/{pull_id}"): ("200", "Pull"),
    ("get", "/pulls/{pull_id}/events"): ("200", "text/event-stream"),
    # separating loading, features and analysis policy (docs/DATA_SPEC_CHANGES.md, DS-24)
    ("get", "/feature-specs"): ("200", "[FeatureSpecInfo]"),
    ("get", "/feature-specs/{name}"): ("200", "FeatureSpecInfo"),
    ("get", "/learned-sets"): ("200", "[LearnedSetInfo]"),
    ("get", "/learned-sets/{set_id}"): ("200", "LearnedSetInfo"),
    ("post", "/datasets/{dataset_id}/step-discovery"): ("202", "JobRef"),
    ("post", "/discovery/runs"): ("202", "JobRef"),
    ("get", "/discovery/runs"): ("200", "[RunSummary]"),
    ("get", "/discovery/runs/{run_id}"): ("200", "RunDetail"),
    ("post", "/discovery/runs/{run_id}/learned-sets"): ("201", "LearnedSetInfo"),
    ("get", "/jobs/{job_id}"): ("200", "Job"),
    ("post", "/feature-spec-drafts"): ("201", "FeatureSpecDraftInfo"),
    ("get", "/feature-spec-drafts"): ("200", "[FeatureSpecDraftInfo]"),
    ("get", "/feature-spec-drafts/{draft_id}"): ("200", "FeatureSpecDraftInfo"),
    ("patch", "/feature-spec-drafts/{draft_id}"): ("200", "FeatureSpecDraftInfo"),
    ("delete", "/feature-spec-drafts/{draft_id}"): ("204", None),
    ("get", "/feature-spec-drafts/{draft_id}/files/{path}"): ("200", "FileContent"),
    ("put", "/feature-spec-drafts/{draft_id}/files/{path}"): ("200", "FeatureSpecDraftInfo"),
    ("delete", "/feature-spec-drafts/{draft_id}/files/{path}"): ("200", "FeatureSpecDraftInfo"),
    ("post", "/feature-spec-drafts/{draft_id}/validate"): ("202", "JobRef"),
    ("get", "/feature-spec-drafts/{draft_id}/validation"): ("200", "ValidationReport"),
    ("post", "/feature-spec-drafts/{draft_id}/preview"): ("200", "FeaturePreview"),
    ("post", "/feature-spec-drafts/{draft_id}/publish"): ("201", "FeatureSpecInfo"),
    ("get", "/feature-specs/{name}/versions"): ("200", "[FeatureSpecInfo]"),
    ("get", "/feature-specs/{name}/{version}/export"): ("200", "application/zip"),
    ("post", "/feature-specs/import"): ("201", "FeatureSpecDraftInfo"),
    ("delete", "/feature-specs/{name}/{version}"): ("204", None),
    ("get", "/datasets/{dataset_id}/profile"): ("200", "DatasetProfile"),
    ("get", "/datasets/{dataset_id}/units"): ("200", "UnitPage"),
    ("post", "/datasets/{dataset_id}/features/preview"): ("200", "FeaturesPreview"),
}
REQUEST_BODIES = {("post", "/datasets"): "RegisterDataset",
                  ("post", "/datasets/{dataset_id}/preview"): "PreviewSpecs",
                  ("post", "/runs"): "CreateRun",
                  ("post", "/adapter-drafts"): "CreateDraft",
                  ("patch", "/adapter-drafts/{draft_id}"): "RenameDraft",
                  ("put", "/adapter-drafts/{draft_id}/files/{path}"): "WriteFile",
                  ("post", "/adapter-drafts/{draft_id}/preview"): "PreviewRequest",
                  ("post", "/discovery/runs"): "DiscoveryRequest",
                  ("post", "/discovery/runs/{run_id}/learned-sets"): "CreateLearnedSet",
                  ("post", "/feature-spec-drafts"): "CreateFeatureSpecDraft",
                  ("patch", "/feature-spec-drafts/{draft_id}"): "RenameDraft",
                  ("put", "/feature-spec-drafts/{draft_id}/files/{path}"): "WriteFile",
                  ("post", "/feature-spec-drafts/{draft_id}/preview"): "PreviewRequest",
                  ("post", "/plans"): "PlanRequestBody",
                  ("post", "/sources"): "CreateSource",
                  ("patch", "/sources/{source_id}"): "PatchSource",
                  ("post", "/datasets/{dataset_id}/step-discovery"): "StepDiscoveryRequest",
                  ("post", "/datasets/{dataset_id}/features/preview"): "PreviewFeatures"}
# Bodies that may be left out entirely.
OPTIONAL_BODIES = {("post", "/snapshots"): "CreateSnapshot",
                   ("post", "/sources/{source_id}/pulls"): "StartPull"}
# The persistent storage spec changes these operations of the planning snapshot on purpose:
# registration takes a committed snapshot instead of a local path (RegisterDataset
# {snapshot_id, label}; 404 for an unknown snapshot and 409 for one not committed replace the
# 403 of disabled local paths), an upload becomes a
# snapshot that is committed and registered in one call, and deleting a dataset leaves its
# snapshot; each now says so in its description.
STORAGE_CHANGED = {"/datasets", "/datasets/upload", "/datasets/{dataset_id}"}
# The separation of loading, features and analysis policy adds the features of a build to
# these: the preview body (PreviewSpecs: AnalysisSettings and `features`) and the runs (a
# CreateRun's `features`, a Run's `features`), and adds its own paths.
FEATURES_CHANGED = {"/datasets/{dataset_id}/preview", "/runs", "/runs/{run_id}",
                    "/runs/{run_id}/cancel"}
FEATURES_ADDED = {"/feature-specs", "/feature-specs/{name}", "/learned-sets",
                  "/learned-sets/{set_id}", "/datasets/{dataset_id}/step-discovery",
                  "/datasets/{dataset_id}/profile", "/datasets/{dataset_id}/units",
                  "/datasets/{dataset_id}/features/preview", "/discovery/runs",
                  "/discovery/runs/{run_id}", "/discovery/runs/{run_id}/learned-sets",
                  "/jobs/{job_id}", "/feature-spec-drafts", "/feature-spec-drafts/{draft_id}",
                  "/feature-spec-drafts/{draft_id}/files/{path}",
                  "/feature-spec-drafts/{draft_id}/validate",
                  "/feature-spec-drafts/{draft_id}/validation",
                  "/feature-spec-drafts/{draft_id}/preview",
                  "/feature-spec-drafts/{draft_id}/publish", "/feature-specs/{name}/versions",
                  "/feature-specs/{name}/{version}/export", "/feature-specs/import",
                  "/feature-specs/{name}/{version}"}
# Phase 5 of the separation removes discovery on drafts (section 8.4): discovery runs on
# registered datasets (/discovery/runs) and writes learned sets.
FEATURES_REMOVED = {"/adapter-drafts/{draft_id}/discovery-data",
                    "/adapter-drafts/{draft_id}/discovery-data/from-snapshot",
                    "/adapter-drafts/{draft_id}/discover", "/adapter-drafts/{draft_id}/discovery",
                    "/adapter-drafts/{draft_id}/discovery/runs/{run_id}",
                    "/adapter-drafts/{draft_id}/discovery/runs/{run_id}/apply"}


@pytest.fixture(scope="module")
def schema():
    return create_app().openapi()


def _ref(name):
    return {"$ref": f"#/components/schemas/{name}"}


def _response_schema(response, expected):
    """The response's schema in ENDPOINTS' notation."""
    content = response.get("content", {})
    if expected is None:
        return None if not content else content
    if "/" in expected:
        return expected if expected in content else sorted(content)
    s = content["application/json"]["schema"]
    if s.get("type") == "array":
        return f"[{s['items']['$ref'].rsplit('/', 1)[1]}]"
    if "$ref" in s:
        return s["$ref"].rsplit("/", 1)[1]
    return s.get("type")


def test_ct01_committed_contract_is_current():
    with open(CONTRACT, encoding="utf-8") as fh:
        committed = fh.read()
    assert committed == schema_text(), ("frontend/openapi.json is stale: run "
                                        "`python -m service.openapi -o frontend/openapi.json`")


def test_ct02_every_endpoint_with_its_response_model(schema):
    found = {(method, path.removeprefix(API_PREFIX))
             for path, ops in schema["paths"].items() for method in ops}
    assert found == set(ENDPOINTS)
    for (method, path), (status, expected) in ENDPOINTS.items():
        op = schema["paths"][API_PREFIX + path][method]
        assert status in op["responses"], (method, path)
        assert _response_schema(op["responses"][status], expected) == expected, (method, path)
        for code, response in op["responses"].items():
            if code[0] in "45":
                assert response["content"]["application/json"]["schema"] == _ref("Problem")
    for (method, path), model in REQUEST_BODIES.items():
        body = schema["paths"][API_PREFIX + path][method]["requestBody"]
        assert body["content"]["application/json"]["schema"] == _ref(model)
    for (method, path), model in OPTIONAL_BODIES.items():
        body = schema["paths"][API_PREFIX + path][method]["requestBody"]
        assert not body.get("required")
        assert body["content"]["application/json"]["schema"]["anyOf"] == [
            _ref(model), {"type": "null"}]
    put = schema["paths"][API_PREFIX + "/snapshots/{snapshot_id}/files/{relpath}"]["put"]
    assert put["requestBody"]["required"]
    assert list(put["requestBody"]["content"]) == ["application/octet-stream"]
    for method, path in (("post", "/datasets/upload"),
                         ("post", "/adapter-drafts/{draft_id}/fixture"),
                         ("post", "/adapters/import"), ("post", "/feature-specs/import")):
        upload = schema["paths"][API_PREFIX + path][method]["requestBody"]
        assert "multipart/form-data" in upload["content"], path


def test_ct02_event_schemas(schema):
    schemas = schema["components"]["schemas"]
    for name, cls in {**m.EVENTS, **m.JOB_EVENTS, **m.PULL_EVENTS}.items():
        assert cls.__name__ in schemas, name
        assert set(schemas[cls.__name__]["properties"]) == set(cls.model_fields)
    assert set(m.EVENTS) == {"run.status", "task.finished", "spec.finished", "run.error"}
    assert [m.EVENTS[n].__name__ for n in sorted(m.EVENTS)] == [
        "EventRunError", "EventRunStatus", "EventSpecFinished", "EventTaskFinished"]
    assert set(m.JOB_EVENTS) == {"job.status", "stage.finished", "check.finished", "job.error"}
    assert set(m.PULL_EVENTS) == {"pull.status", "pull.progress", "pull.error"}


def test_sv06_existing_operations_unchanged(schema):
    """Planning spec SV-06: every operation before planning is byte-identical; planning only
    adds its two paths, its models and the PLAN_INVALID code. The persistent storage spec
    changes the dataset operations of STORAGE_CHANGED (and nothing else of the snapshot) and
    adds its own paths."""
    before = planning_snapshots.load("api_paths")
    now = {p: json.dumps(op, sort_keys=True, ensure_ascii=False)
           for p, op in schema["paths"].items()}
    changed = {API_PREFIX + p for p in STORAGE_CHANGED | FEATURES_CHANGED}
    removed = {API_PREFIX + p for p in FEATURES_REMOVED}
    assert not removed & set(now)
    removed &= set(before)                  # .../from-snapshot came with the storage spec
    assert changed <= set(before)
    assert {p: now.get(p) for p in before if p not in changed | removed} == {
        p: op for p, op in before.items() if p not in changed | removed}
    storage = {API_PREFIX + path for _, path in ENDPOINTS
               if path.startswith(("/snapshots", "/sources", "/pulls"))}
    assert set(now) - set(before) == {f"{API_PREFIX}/plan-presets", f"{API_PREFIX}/plans",
                                      *storage, *(API_PREFIX + p for p in FEATURES_ADDED)}
    schemas = schema["components"]["schemas"]
    assert {"PresetInfo", "PlanRequestBody", "PlanResponse"} <= set(schemas)
    assert "PLAN_INVALID" in typing.get_args(m.ErrorCode)


def test_sv06_plan_body_is_the_plan_file():
    """The request body has the tables and keys of a plan file (`data.plans.TABLES`)."""
    tables = m.PlanRequestBody.model_fields
    assert set(tables) == set(plans.TABLES)
    for name, field in tables.items():
        keys = set(plans.TABLES[name]) | ({"id"} if name == "plan" else set())
        assert set(field.annotation.model_fields) == keys, name


def _enum(alias):
    return list(typing.get_args(alias.__value__))


def test_code_enums_are_the_cores():
    """The codes the core writes: the labels `verdict.decide` returns, the modifiers
    `verdict.modifiers` adds, the reasons `planner` skips with (precondition or execution)."""
    decide, mods = inspect.getsource(verdict.decide), inspect.getsource(verdict.modifiers)
    plan = inspect.getsource(planner)
    assert set(_enum(m.VerdictLabel)) == set(re.findall(r'verdict\("([A-Z_]+)"', decide))
    assert set(_enum(m.Modifier)) == set(re.findall(r'out\.add\("([A-Z_]+)"\)', mods))
    assert set(_enum(m.SkipReason)) == (set(re.findall(r'_skip\("([A-Z_]+)"\)', plan))
                                        | set(re.findall(r'reason="([A-Z_]+)"', plan)))


def test_code_enums_are_named_schemas(schema):
    schemas = schema["components"]["schemas"]
    for alias in (m.VerdictLabel, m.Modifier, m.SkipReason):
        assert schemas[alias.__name__] == {"enum": _enum(alias), "type": "string"}
    verdict_ = schemas["Verdict"]["properties"]
    assert verdict_["label"] == _ref("VerdictLabel")
    assert verdict_["modifiers"]["items"] == _ref("Modifier")
    assert verdict_["reason"]["anyOf"] == [_ref("SkipReason"), {"type": "null"}]
