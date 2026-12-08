"""Separating loading, features and analysis policy, phase 5 (docs/DATA_SPEC_CHANGES.md DS-24;
the spec's sections 8.1 to 8.4 and T-18, T-19): spec_version 2 adapters, stored feature specs
and their drafts, and the converter `adapters.convert_v2`.
"""
from __future__ import annotations

import dataclasses
import glob
import os
import shutil

import legacy_discovery as legacy
import numpy as np
import pytest
import yaml
from discovery_draft import NAME, VERSION, make_demo, make_draft
from test_separation import catalog_view, digests

from data import assemble, learned, manifest, materialize, specs
from data import discovery_runs as D
from data.adapters import base, convert_v2
from data.adapters.build import publish, validate
from data.adapters.build.drafts import DraftRepository
from data.adapters.load.adapter import SpecAdapter
from data.adapters.utils import spec as s
from data.adapters.utils.definition import read_definition
from data.adapters.utils.errors import DraftNotValidated, FeatureSpecExists, SpecError
from data.contracts import DataError, FeatureSelection
from data.discovery.testing import FIXED_SET, FixedDiscoveryModule
from data.features import base as fbase
from data.features import build as fbuild
from data.features import load as fload

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORED = os.path.join(ROOT, "test", "stored")
STORED_DEFS = sorted(os.path.dirname(p) for p in glob.glob(os.path.join(STORED, "*", "*",
                                                                         "adapter.yaml")))
MPRA_DEF = os.path.join(STORED, "mpra_polysome_stored", "1.0.0")


@pytest.fixture
def stores(tmp_path):
    """Empty adapter, feature spec and learned set stores, served for the test."""
    homes = {k: str(tmp_path / k) for k in ("adapters", "features", "learned", "discovery")}
    base.use_store(homes["adapters"])
    fload.use_store(homes["features"])
    learned.use_home(homes["learned"])
    D.use_home(homes["discovery"])
    yield homes
    base.use_store(None)
    fload.use_store(None)
    learned.use_home(None)
    D.use_home(None)


def mpra_spec() -> s.AdapterSpec:
    with open(os.path.join(MPRA_DEF, "adapter.yaml"), encoding="utf-8") as fh:
        return s.check(fh.read())


def featurespec(**extra) -> dict:
    data = {"spec_version": 1, "name": "mpra_extra", "version": "1.0.0",
            "description": "More features.",
            "adapter": {"name": "mpra_polysome_stored", "unit_contract": "stored:x"},
            "features": [{"name": "position", "role": "covariate",
                          "source": {"position_index": {}}, "encode": {"categorical": {}},
                          "doc": "The fraction."},
                         {"name": "last3", "role": "hypothesis",
                          "source": {"window": {"of": "seq", "last": 3, "alphabet": "dna"}},
                          "encode": {"multi_categorical": {}}, "cross_with_position": True,
                          "doc": "The last three bases."}],
            "catalog": [{"name": "LAST3", "components": ["last3"], "plant": {"trend": {}},
                         "description": "the last three bases"}]}
    data.update(extra)
    return data


# --- T-18: feature spec checks -----------------------------------------------------------------

def test_t18_a_valid_feature_spec_parses_against_its_adapter():
    fs = s.parse_featurespec(featurespec(), mpra_spec())
    assert [f.name for f in fs.features] == ["position", "last3"]
    assert fs.adapter.name == "mpra_polysome_stored"


def test_t18_learned_sources_and_origins_are_refused():
    data = featurespec()
    data["features"].append({"name": "disc_x", "role": "hypothesis",
                             "source": {"learned": {"file": "learned/disc_x.json", "of": "seq"}},
                             "encode": {"continuous": {"standardize": True}},
                             "cross_with_position": True, "doc": "x"})
    with pytest.raises(SpecError) as err:
        s.parse_featurespec(data, mpra_spec())
    assert any("learned" in p for p in err.value.problems), err.value.problems
    data = featurespec()
    data["catalog"][0]["origin"] = {"run": "r_000000000000", "key": "k", "status": "STRONG"}
    with pytest.raises(SpecError) as err:
        s.parse_featurespec(data, mpra_spec())
    assert any("origin" in p for p in err.value.problems), err.value.problems


def test_t18_a_feature_param_may_not_repeat_a_loader_param():
    data = featurespec(params={"min_reads": {"type": "int", "default": 3, "doc": "x"}})
    with pytest.raises(SpecError) as err:
        s.parse_featurespec(data, mpra_spec())
    assert "params.min_reads: the adapter has a loader param of this name" in err.value.problems


def test_t18_v04_resolves_against_the_adapter():
    data = featurespec()
    data["features"][1]["source"]["window"]["of"] = "no_such_field"
    with pytest.raises(SpecError) as err:
        s.parse_featurespec(data, mpra_spec())
    assert any("no_such_field" in p for p in err.value.problems), err.value.problems
    data = featurespec()                     # a loader param of the adapter may be referenced
    data["features"][1]["source"]["window"]["last"] = {"param": "nt_window"}
    s.parse_featurespec(data, mpra_spec())
    with pytest.raises(SpecError):           # ... but not without the adapter's
        s.parse_featurespec(data, None)


# --- 8.1: spec_version 2 adapters --------------------------------------------------------------

def v2_text(**extra) -> str:
    with open(os.path.join(MPRA_DEF, "adapter.yaml"), encoding="utf-8") as fh:
        data = s.load_yaml(fh.read())
    data = {k: v for k, v in data.items() if k not in s.MOVED_TO_FEATURE_SPECS}
    data["spec_version"] = 2
    data["analysis_defaults"] = {k: v for k, v in data.get("analysis_defaults", {}).items()
                                 if k in s.adapter_default_keys()}
    data.update(extra)
    return yaml.safe_dump(data, sort_keys=False)


def test_v2_adapters_declare_no_features():
    s.check(v2_text())
    for key in ("features", "catalog", "discovery"):
        with pytest.raises(SpecError) as err:
            s.check(v2_text(**{key: []}))
        assert f"{key}: moved to feature specs in spec_version 2" in err.value.problems
    with pytest.raises(SpecError) as err:
        s.check(v2_text(analysis_defaults={"hypotheses": ["X"]}))
    assert any("analysis_defaults" in p for p in err.value.problems), err.value.problems


def test_v2_adapter_without_default_features_needs_a_choice(stores):
    folder = os.path.join(stores["adapters"], "..", "v2")
    shutil.copytree(MPRA_DEF, folder)
    with open(os.path.join(folder, "adapter.yaml"), "w", encoding="utf-8") as fh:
        fh.write(v2_text())
    adapter = SpecAdapter.from_definition(read_definition(folder))
    with pytest.raises(DataError, match="has no default feature spec; choose one"):
        fbase.default_for(adapter)


def test_new_adapter_drafts_are_spec_version_2(stores):
    drafts = DraftRepository(stores["adapters"], reserved=base.builtins())
    draft = drafts.create("fresh", "1.0.0", store=base.repository())
    text = drafts.read_file(draft.id, "adapter.yaml")
    assert "spec_version: 2" in text and "\nfeatures:" not in text


# --- 8.3, T-19: the converter --------------------------------------------------------------------

def convert_and_publish(name: str, version: str, stores: dict) -> convert_v2.Converted:
    """Convert a published v1 adapter, then validate and publish both drafts."""
    adapter_drafts = DraftRepository(stores["adapters"], reserved=base.builtins())
    feature_drafts = fbuild.FeatureSpecDrafts(stores["features"])
    out = convert_v2.convert(name, version, adapter_drafts=adapter_drafts,
                             feature_drafts=feature_drafts, learned_root=stores["learned"])
    assert out.adapter.problems == () and out.adapter.version == convert_v2.next_major(version)
    root = adapter_drafts.path(out.adapter.id)
    result = validate.validate(root, name=name, version=out.adapter.version,
                               reserved=base.builtins())
    assert result.ok, (result.errors, result.conformance)
    publish.publish(root, stores["adapters"], name, out.adapter.version)
    features = feature_drafts.get(out.features.id)
    assert features.problems == (), features.problems
    root = feature_drafts.path(out.features.id)
    result = fbuild.validate(root, name=out.features.name, version=out.features.version)
    assert result.ok, (result.errors, result.conformance)
    fbuild.publish(root, stores["features"], out.features.name, out.features.version)
    return out


def build_pinned(manifest_path: str, version: str, selection: FeatureSelection | None = None):
    m = dataclasses.replace(manifest.load(manifest_path), adapter_version=version,
                            adapter_pinned=True)
    return assemble.build(m, selection)


def plants(built) -> list:
    out = []
    for h in built.catalog:
        found = h.plant(built.dataset, 0.5) if h.plant is not None else {}
        out.append((h.name, {k: np.asarray(v).round(12).tolist() for k, v in found.items()}))
    return out


def spec_ids(built) -> list[str]:
    found = specs.build(built.dataset, built.catalog, materialize.build_defaults(built), {})
    return [specs.spec_id(x) for x in found]


def assert_equal_builds(v1, v2) -> None:
    assert digests(v1.dataset) == digests(v2.dataset)
    assert catalog_view(v1.catalog) == catalog_view(v2.catalog)
    assert plants(v1) == plants(v2)
    for field in ("units_annotated", "units_kept", "drops", "depth"):
        assert getattr(v1.qc, field) == getattr(v2.qc, field), field
    assert {k: repr(v) for k, v in v1.qc.reads.items()} == {
        k: repr(v) for k, v in v2.qc.reads.items()}
    assert spec_ids(v1) == spec_ids(v2)


@pytest.mark.parametrize("definition", STORED_DEFS,
                         ids=lambda p: os.path.relpath(p, STORED).replace(os.sep, "/"))
def test_t19_the_converter_keeps_every_build(stores, definition):
    """The v1 fixture built with v1, and with v2 plus the feature spec: equal features, strata,
    catalog (plants at 0.5), QC and spec ids."""
    name, version = os.path.relpath(definition, STORED).replace(os.sep, "/").split("/")
    publish.publish(definition, stores["adapters"], name, version)
    out = convert_and_publish(name, version, stores)
    assert out.learned_set is None
    fixture = os.path.join(definition, "fixture", "manifest.toml")
    v1 = build_pinned(fixture, version)
    v2 = build_pinned(fixture, out.adapter.version)
    assert v2.dataset.provenance["features"]["name"] == out.features.name
    assert_equal_builds(v1, v2)
    v2_adapter = base.get(name, out.adapter.version)
    assert v2_adapter.spec.spec_version == 2
    assert fbase.default_for(v2_adapter).name == f"{name}_default"


def test_t19_applied_discovery_becomes_a_learned_set(stores, tmp_path):
    """A v1 adapter with applied discovery converts into the adapter, the feature spec without
    the learned features, and a learned set holding them: the fixture builds the same."""
    demo = make_demo(str(tmp_path / "demo"))
    module = FixedDiscoveryModule([FIXED_SET])
    run_id = demo.run(module, D.DiscoveryRequest(
        module=module.info.name, params={},
        scheme=D.SchemeRequest(type="adaptive", seed=7, cap=0.5, schedule=(0.25,),
                               strength=D.StrengthSpec(b=5))), min_subsample_units=10).run_id
    drafts, did = make_draft(str(tmp_path / "drafts"))
    legacy.apply(drafts, did, run_id, demo.root, D.AllStrong())
    publish.publish(drafts.path(did), stores["adapters"], NAME, VERSION)
    out = convert_and_publish(NAME, VERSION, stores)
    ls = out.learned_set
    assert ls is not None and (ls.exclusion, ls.key, ls.scorer["kind"]) == ("MASK", "unit",
                                                                           "sequence")
    assert [f["name"] for f in ls.features] == ["disc_kmer_atgat", "disc_kmer_ctgac",
                                                "disc_kmer_gcgcg"]
    assert ls.adapter["unit_contract"] == base.unit_contract(base.get(NAME, "2.0.0"))
    fixture = os.path.join(base.repository().open(NAME, VERSION).fixture, "manifest.toml")
    v1 = build_pinned(fixture, VERSION)
    v2 = build_pinned(fixture, "2.0.0", FeatureSelection(learned_sets=(ls.id,)))
    assert_equal_builds(v1, v2)
    features = s.load_yaml(fload.repository().open(f"{NAME}_default", "1.0.0").spec_text)
    assert not [f for f in features["features"] if f["name"].startswith("disc_")]


def test_t19_the_converter_refuses_v2_and_published_targets(stores):
    publish.publish(MPRA_DEF, stores["adapters"], "mpra_polysome_stored", "1.0.0")
    convert_and_publish("mpra_polysome_stored", "1.0.0", stores)
    with pytest.raises(SpecError, match="only spec_version 1"):
        convert_v2.convert("mpra_polysome_stored", "2.0.0",
                           adapter_drafts=DraftRepository(stores["adapters"]),
                           feature_drafts=fbuild.FeatureSpecDrafts(stores["features"]))
    with pytest.raises(Exception) as err:       # 2.0.0 is published now
        convert_v2.convert("mpra_polysome_stored", "1.0.0",
                           adapter_drafts=DraftRepository(stores["adapters"]),
                           feature_drafts=fbuild.FeatureSpecDrafts(stores["features"]))
    assert type(err.value).__name__ == "AdapterExists"


# --- 8.2: feature spec drafts ------------------------------------------------------------------

def test_feature_spec_drafts_validate_publish_and_select(stores):
    publish.publish(MPRA_DEF, stores["adapters"], "mpra_polysome_stored", "1.0.0")
    drafts = fbuild.FeatureSpecDrafts(stores["features"])
    draft = drafts.create("mpra_last3", "1.0.0", store=fload.repository(),
                          adapter=("mpra_polysome_stored", "1.0.0"))
    assert draft.adapter == ("mpra_polysome_stored", "1.0.0") and draft.problems == ()
    root = drafts.path(draft.id)
    with pytest.raises(DraftNotValidated):
        fbuild.publish_draft(drafts, draft.id, stores["features"])
    result = fbuild.validate(root, name="mpra_last3", version="1.0.0")
    assert result.ok, (result.errors, result.conformance)
    drafts.save_validation(draft.id, job_id="job_x", content_hash=result.content_hash, ok=True,
                           report={})
    ref = fbuild.publish_draft(drafts, draft.id, stores["features"])
    assert (ref.name, ref.version) == ("mpra_last3", "1.0.0")
    with pytest.raises(FeatureSpecExists):
        drafts.create("mpra_last3", "1.0.0", store=fload.repository(),
                      adapter=("mpra_polysome_stored", "1.0.0"))
    spec = fbase.get("mpra_last3")
    assert fbase.kind(spec) == "stored" and spec.adapter == "mpra_polysome_stored"
    fixture = os.path.join(MPRA_DEF, "fixture", "manifest.toml")
    built = assemble.build(manifest.load(fixture), FeatureSelection(spec="mpra_last3"))
    assert built.dataset.provenance["features"]["name"] == "mpra_last3"
    # a copy of the published spec, then export and import
    copy = drafts.create("mpra_last3", "1.1.0", ("mpra_last3", "1.0.0"),
                         store=fload.repository())
    assert "version: 1.1.0" in drafts.read_file(copy.id, "featurespec.yaml")
    data = fbuild.export_zip(stores["features"], "mpra_last3", "1.0.0")
    imported = fbuild.import_zip(data, drafts)
    assert (imported.name, imported.version) == ("mpra_last3", "1.0.0")
    with pytest.raises(SpecError):
        drafts.write_file(copy.id, "adapter.yaml", "x")


def test_feature_spec_draft_file_rules(stores):
    publish.publish(MPRA_DEF, stores["adapters"], "mpra_polysome_stored", "1.0.0")
    drafts = fbuild.FeatureSpecDrafts(stores["features"])
    draft = drafts.create("mpra_x", "1.0.0", store=fload.repository(),
                          adapter=("mpra_polysome_stored", "1.0.0"))
    text = drafts.read_file(draft.id, "featurespec.yaml")
    bad = drafts.write_file(draft.id, "featurespec.yaml", text.replace(
        "role: covariate", "role: covariate\n    origin: {run: r_000000000000, key: k, "
        "status: STRONG}", 1))
    assert bad.problems, "an origin is refused"
    drafts.write_file(draft.id, "featurespec.yaml", text)
    stale = drafts.write_file(draft.id, "fixture.json", '{"adapter_version": "9.9.9"}\n')
    assert any("9.9.9" in p for p in stale.problems)
    with pytest.raises(SpecError):
        drafts.replace_fixture(draft.id, [("manifest.toml", b"")])
    with pytest.raises(SpecError):
        drafts.create("mpra_y", "1.0.0", store=fload.repository())

