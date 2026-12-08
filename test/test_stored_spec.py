"""Stored adapters: the spec schema (SS-01 .. SS-08) and the Starlark runtime (SR-01 .. SR-09,
SR-08 in test_stored_service.py). Adapter builder spec section 10; deviations in
docs/ADAPTER_BUILDER_SPEC_CHANGES.md."""
from __future__ import annotations

import os
import shutil

import pytest

from core import rng
from data import assemble, manifest
from data.adapters import base, mpra
from data.adapters.load.adapter import SpecAdapter
from data.adapters.utils import builtins as bi
from data.adapters.utils import spec as s
from data.adapters.utils import starlark_rt as rt
from data.adapters.utils.definition import read_definition
from data.adapters.utils.errors import SpecError, StarlarkError
from data.features.presets import mpra as mpra_fs

STORED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stored")
MPRA_DEF = os.path.join(STORED, "mpra_polysome_stored", "1.0.0")
# The v1 draft template (new drafts are v2 since DS-24): the v1 schema with features and
# catalog, which these tests check.
V1_TEMPLATE = """# A new stored adapter. Declare how count files are read, what a unit is and which features
# the analysis tests; logic/*.star files hold per-unit logic (see the adapter builder spec).
spec_version: 1
name: {name}
version: {version}
description: Describe the assay.
unit: one unit
positions: the positions of a unit, in order

inputs:
  counts:
    format: csv
    layout: wide
    unit_field: key
    unit_column: unit
    position_columns: digits

units:
  id: {{hash: {{of: key, purpose: id}}}}
  group: {{hash_buckets: {{of: key, purpose: group, n: 20}}}}
  length: n_positions
  anchor: 0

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
MINIMAL = V1_TEMPLATE.format(name="tiny_assay", version="0.1.0")


def problems(text: str, **kwargs) -> list[str]:
    with pytest.raises(SpecError) as err:
        s.check(text, **kwargs)
    return list(err.value.problems)


def edited(text: str, old: str, new: str) -> str:
    assert old in text
    return text.replace(old, new, 1)


def logic(source: str, params: dict | None = None) -> rt.LogicModule:
    return rt.load_logic([("t.star", source)], params or {})


def starlark_error(call) -> StarlarkError:
    with pytest.raises(StarlarkError) as err:
        call()
    return err.value


def stored_copy(tmp_path, star_edit=None) -> SpecAdapter:
    """The stored MPRA definition copied to tmp_path, its features.star edited."""
    root = str(tmp_path / "def")
    shutil.copytree(MPRA_DEF, root)
    if star_edit is not None:
        path = os.path.join(root, "logic", "features.star")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(star_edit(text))
    return SpecAdapter.from_definition(read_definition(root), reserved=base.builtins())


# --- Spec schema (SS) --------------------------------------------------------------------------

def test_ss01_minimal_spec_round_trips():
    data = s.load_yaml(MINIMAL)
    spec = s.check(MINIMAL)
    assert (spec.name, spec.version) == ("tiny_assay", "0.1.0")
    assert s.to_data(spec) == data
    with open(os.path.join(MPRA_DEF, "adapter.yaml"), encoding="utf-8") as fh:
        full = fh.read()
    assert s.to_data(s.check(full)) == s.load_yaml(full)


def test_ss02_unknown_key_with_its_path():
    text = edited(MINIMAL, "    encode: {categorical: {}}", "    encodee: {categorical: {}}")
    assert any(p.startswith("features[0].encodee") for p in problems(text))


def test_ss03_every_problem_at_once():
    text = edited(MINIMAL, "spec_version: 1", "spec_version: 3")
    text = edited(text, "    format: csv", "    format: xlsx")
    text = edited(text, "    role: covariate", "    role: nuisance")
    found = problems(text)
    assert len(found) == 3, found
    assert [p.split(":")[0] for p in found] == ["spec_version", "inputs.counts.format",
                                                "features[0].role"]


def test_ss04_param_default_outside_its_range():
    text = edited(MINIMAL, "inputs:", "params:\n  n_groups: {type: int, default: 0, min: 1, "
                                       "doc: groups}\n\ninputs:")
    assert any("n_groups" in p and "below min" in p for p in problems(text))


def test_ss05_references():
    hypothesis = ("  - {name: flag, role: hypothesis, source: {window: {of: key, last: 2, "
                  "alphabet: dna}}, encode: {multi_categorical: {}}, cross_with_position: true, "
                  "doc: d}\n\ncatalog:")
    with_hyp = edited(MINIMAL, "\ncatalog: []", "\n" + hypothesis)
    missing = with_hyp + "\n  - {name: X, components: [nope], plant: {trend: {}}, " \
                         "description: d}\n"
    covariate = with_hyp + "\n  - {name: X, components: [position], plant: {trend: {}}, " \
                           "description: d}\n"
    assert any("'nope' is not a hypothesis feature" in p for p in problems(missing))
    assert any("'position' is not a hypothesis feature" in p for p in problems(covariate))
    later = edited(MINIMAL, "\ncatalog: []", "\n  - {name: early, role: hypothesis, source: "
                   "{permute: {of: late, seed: [a]}}, encode: flag, cross_with_position: true, "
                   "doc: d}\n" + hypothesis.replace("name: flag", "name: late") + " []")
    assert any("'late' is not an earlier unit-level" in p for p in problems(later))


def test_ss06_builtin_name_rejected():
    text = edited(MINIMAL, "name: tiny_assay", "name: mpra_polysome")
    assert any("built-in adapter" in p for p in problems(text, reserved=base.builtins()))


def test_ss07_unsafe_yaml_rejected_without_running_it(tmp_path):
    marker = tmp_path / "ran"
    text = f"!!python/object/apply:os.system ['echo x > \"{marker}\"']\n"
    with pytest.raises(SpecError):
        s.check(text)
    assert not marker.exists()


def test_ss08_param_references_resolve_after_the_manifest(tmp_path):
    adapter = stored_copy(tmp_path)
    m = manifest.load(adapter.conformance_fixture(str(tmp_path / "fx")), known_adapters=[
        adapter.name])
    assert adapter.param_defaults["n_groups"] == 20 and m.params["n_groups"] == 4
    for n_groups in (4, 12):                    # the manifest's value, then one set over it
        params = assemble.resolve_params(adapter.param_defaults,
                                         {**m.params, "n_groups": n_groups})
        raw = adapter.read(m, params)
        records, _ = adapter.units(raw, params)
        assert records and all(r.group == mpra.group_of(raw.units[r.id]["seq"], n_groups)
                               for r in records)


# --- Starlark runtime (SR) ---------------------------------------------------------------------

def test_sr01_orf_classes_ported():
    with open(os.path.join(MPRA_DEF, "logic", "features.star"), encoding="utf-8") as fh:
        module = logic(fh.read())
    m = manifest.load(mpra.conformance_fixture(os.path.join(os.environ["ADAPTER_HOME"],
                                                            "sr01")))
    seqs = sorted(mpra.read(m, assemble.loader_params(mpra.ADAPTER, m))
                  .sequences.values())
    assert module.call_batch("orf_classes", seqs) == [mpra_fs.orf_classes(x) for x in seqs]


def test_sr02_load_is_forbidden():
    err = starlark_error(lambda: rt.load_logic([("a.star", "x = 1\n"),
                                                ("b.star", 'load("x.star", "f")\n')], {}))
    assert (err.kind, err.file, err.line) == ("LOAD_FORBIDDEN", "b.star", 1)


@pytest.mark.parametrize("name", ["open", "exec", "eval", "__import__", "getattr", "globals"])
def test_sr03_host_names_are_undefined(name):
    err = starlark_error(lambda: logic(f"def f(u):\n    return {name}\n"))
    assert err.kind == "SYNTAX" and f"`{name}` not found" in err.message


def test_sr03_builtin_results_hold_no_host_attributes():
    module = logic("def f(u):\n    return encode(u).__class__\n")
    assert starlark_error(lambda: module.call_batch("f", ["A"])).kind == "RUNTIME"


def test_sr04_values_outside_the_data_types():
    module = logic("def f(u):\n    return f\n")
    assert starlark_error(lambda: module.call_batch("f", [1])).kind == "TYPE"
    assert starlark_error(lambda: rt.to_starlark({1}, "f")).kind == "TYPE"


def test_sr05_contract_names_function_and_unit(tmp_path):
    adapter = stored_copy(tmp_path, lambda t: t.replace(
        'def uaug(unit):\n    return orf_classes(unit["seq"])["uaug"]',
        "def uaug(unit):\n    return 1"))
    with base.override(adapter):
        m = manifest.load(adapter.conformance_fixture(str(tmp_path / "fx")))
        err = starlark_error(lambda: assemble.build(m))
    assert (err.kind, err.function) == ("CONTRACT", "uaug") and err.unit_id is not None


def test_sr06_builtins():
    seqs = ["ACGTACGT", "TTTTATG", ""]
    assert [bi.hash64("id", x) for x in seqs] == [mpra.leader_hash("id", x) for x in seqs]
    assert bi.find_all("AAAA", "AA") == [0, 1, 2]
    assert bi.gc("") == 0.0
    assert bi.encode("ACGTN") == [0, 1, 2, 3, -1]
    assert bi.rng_normal(["a"], 3) == rng.derive(0, "a").standard_normal(3).tolist()
    module = logic('def f(u):\n    return [hash64("id", u), find_all(u, "A"), gc(u)]\n')
    assert module.call_batch("f", ["AATG"]) == [[bi.hash64("id", "AATG"), [0, 1], 0.25]]


@pytest.mark.parametrize("fn", ["f; x", "undefined_fn"])
def test_sr07_unknown_functions_are_refused(fn):
    module = logic("def f(u):\n    return u\n")
    assert starlark_error(lambda: module.call_batch(fn, [1])).kind == "CONTRACT"


def test_sr09_params_are_frozen():
    module = logic('def f(u):\n    PARAMS["min_reads"] = 0\n    return 1\n', {"min_reads": 5})
    assert starlark_error(lambda: module.call_batch("f", [1])).kind == "RUNTIME"
