"""Experiment planning v1, section 7: plan requests and plan tables in the data module (DP-01 to
DP-07). DP-08 is in test_plan_cli.py, DP-09 in test_data_boundary.py, DP-10 in
test_data_specs_export.py."""
from __future__ import annotations

import copy
import math
import re
import tomllib

import pytest

from core import design, prospective
from core.types import InvalidPlan, PlanSpec, Scenario
from data import export, plans
from data.contracts import ManifestError
from data_inputs import PLAN_FILE

SCENARIO = {"n_units": 400, "n_bins": 4, "n_replicates": 3, "reads_per_library": 4e5,
            "depth_spread": 1.0, "beta": 50.0, "prevalence": 0.1}


def complete() -> dict:
    return {"plan": {"id": "p1"}, "scenario": dict(SCENARIO), "question": {"effect": 0.4},
            "design_space": {"replicates": [2, 3], "depth_multipliers": [1, 2]},
            "prices": {"per_library": 300, "per_million_reads": 4}}


def problems(raw: dict) -> tuple[str, ...]:
    with pytest.raises(InvalidPlan) as err:
        plans.resolve(raw)
    return err.value.violations


def test_dp01_resolve_without_a_preset():
    req = plans.resolve(complete())
    assert (req.id, req.preset) == ("p1", None)
    assert req.scenario == Scenario(**SCENARIO)
    assert req.spec == PlanSpec(effect=0.4,
                                design_space={"replicates": (2, 3), "depth_multipliers": (1, 2)},
                                prices={"per_library": 300.0, "per_million_reads": 4.0})
    defaults = {"scenario.baseline", "scenario.n_folds", "scenario.seed", "question.alpha",
                "question.power_target", "question.n_sim", "question.seed"}
    assert {k for k, v in req.sources.items() if v == "default"} == defaults
    given = {f"scenario.{k}" for k in SCENARIO} | {
        "question.effect", "design_space.replicates", "design_space.depth_multipliers",
        "prices.per_library", "prices.per_million_reads"}
    assert {k for k, v in req.sources.items() if v == "user"} == given


def test_dp01_partial_tables_take_defaults_per_key():
    raw = complete()
    raw["design_space"] = {"replicates": [2]}
    del raw["prices"]
    req = plans.resolve(raw)
    assert req.spec.design_space["depth_multipliers"] == (0.5, 1.0, 2.0, 4.0)
    assert req.spec.prices == {"per_library": 0.0, "per_million_reads": 0.0}
    assert req.sources["design_space.depth_multipliers"] == "default"
    assert req.sources["prices.per_library"] == "default"


def test_dp02_preset():
    raw = complete()
    raw["plan"]["preset"] = "placeholder"
    for key in ("beta", "depth_spread"):
        del raw["scenario"][key]
    req = plans.resolve(raw)
    preset = plans.PRESETS["placeholder"]
    assert (req.scenario.beta, req.scenario.depth_spread, req.scenario.baseline) == (
        preset.beta, preset.depth_spread, preset.baseline)
    for key in plans.PRESET_FIELDS:
        assert req.sources[f"scenario.{key}"] == "preset:placeholder"
    raw["scenario"]["beta"] = 80.0
    req = plans.resolve(raw)
    assert req.scenario.beta == 80.0 and req.sources["scenario.beta"] == "user"
    assert req.sources["scenario.depth_spread"] == "preset:placeholder"
    assert req.preset == "placeholder"


def test_dp03_every_problem_at_once():
    raw = complete()
    del raw["scenario"]["beta"]
    raw["extras"] = {"x": 1}
    raw["question"]["colour"] = "red"
    raw["scenario"]["n_bins"] = "four"
    found = problems(raw)
    assert len(found) == 4, found
    assert "scenario.beta: required without a preset" in found
    assert any(p.startswith("extras: unknown table") for p in found)
    assert "question.colour: unknown key" in found
    assert any(p.startswith("scenario.n_bins: ") and "'four'" in p for p in found)


@pytest.mark.parametrize("beta", [math.inf, "inf", "Infinity"])
def test_dp03_infinite_beta(beta):
    raw = complete()
    raw["scenario"]["beta"] = beta
    assert math.isinf(plans.resolve(raw).scenario.beta)


@pytest.mark.parametrize("table, key, value", [
    ("scenario", "n_units", 400.0), ("scenario", "n_units", True), ("scenario", "beta", "big"),
    ("scenario", "baseline", [1, "a", 1, 1]), ("question", "effect", "0.4"),
    ("question", "n_sim", False), ("design_space", "replicates", [2, 3.0]),
    ("prices", "per_library", None)])
def test_dp03_types_before_the_dataclasses(table, key, value):
    raw = complete()
    raw[table][key] = value
    assert [p.split(": ")[0] for p in problems(raw)] == [f"{table}.{key}"]


def test_dp03_unknown_preset_names_the_known_ones():
    raw = complete()
    raw["plan"]["preset"] = "sortseq"
    del raw["scenario"]["beta"]
    assert problems(raw) == ("plan.preset: unknown preset 'sortseq'; presets: placeholder",)


def test_dp03_core_violations_come_with_their_path():
    raw = complete()
    raw["scenario"]["prevalence"] = 2.0
    raw["question"]["alpha"] = 0.7
    raw["design_space"]["replicates"] = [1]
    raw["prices"]["per_library"] = -1
    found = problems(raw)
    assert [p.split(":")[0] for p in found] == [
        "scenario.prevalence", "question.alpha", "design_space.replicates",
        "prices.per_library"]
    raw = complete()
    raw["scenario"] = 5
    assert problems(raw) == ("scenario: must be a table",)


def test_dp04_plan_file(tmp_path):
    path = tmp_path / "plan.toml"
    path.write_text(PLAN_FILE, encoding="utf-8")
    req = plans.load(str(path))
    assert req == plans.resolve(tomllib.loads(PLAN_FILE))
    assert req.id == "sortseq_pilot"
    path.write_text("[plan\nid = 1", encoding="utf-8")
    with pytest.raises(ManifestError):
        plans.load(str(path))
    with pytest.raises(ManifestError):
        plans.load(str(tmp_path / "missing.toml"))


@pytest.mark.parametrize("plan_id, ok", [("a", True), ("A-z_0.9", True), ("x" * 64, True),
                                          ("x" * 65, False), ("a b", False), ("", False),
                                          ("é", False), (7, False)])
def test_dp04_plan_id_pattern(plan_id, ok):
    raw = complete()
    raw["plan"]["id"] = plan_id
    if ok:
        assert plans.resolve(raw).id == plan_id
    else:
        assert [p.split(":")[0] for p in problems(raw)] == ["plan.id"]


def test_dp04_plan_id_required():
    raw = complete()
    del raw["plan"]
    assert problems(raw) == ("plan.id: required",)


def test_dp05_presets_are_valid():
    assert list(plans.PRESETS) == ["placeholder"]
    assert plans.PRESETS["placeholder"].placeholder is True
    minimal = {k: v for k, v in SCENARIO.items() if k not in plans.PRESET_FIELDS}
    for name, preset in plans.PRESETS.items():
        assert preset.name == name and preset.source.strip()
        Scenario(**minimal, **{k: getattr(preset, k) for k in plans.PRESET_FIELDS})


def test_dp06_plan_id():
    raw = complete()
    pid = plans.plan_id(plans.resolve(raw))
    assert re.fullmatch(r"[0-9a-f]{12}", pid)
    renamed = copy.deepcopy(raw)
    renamed["plan"]["id"] = "other"
    reordered = {k: dict(reversed(list(v.items()))) for k, v in reversed(list(raw.items()))}
    assert plans.plan_id(plans.resolve(renamed)) == pid
    assert plans.plan_id(plans.resolve(reordered)) == pid
    for table, key, value in (("scenario", "seed", 1), ("scenario", "beta", 51.0),
                              ("question", "effect", 0.41), ("prices", "per_library", 301),
                              ("design_space", "depth_multipliers", [1, 3])):
        changed = copy.deepcopy(raw)
        changed[table][key] = value
        assert plans.plan_id(plans.resolve(changed)) != pid, (table, key)


def _tables(raw: dict) -> tuple[dict, plans.PlanRequest, object]:
    req = plans.resolve(raw)
    result = prospective.run(req.scenario, req.spec)
    return export.plan_tables(result, req), req, result


def test_dp07_tables():
    raw = complete()
    raw["scenario"]["beta"] = math.inf
    tables, req, result = _tables(raw)
    pid = plans.plan_id(req)
    assert set(tables) == set(export.PLAN_SCHEMAS)
    for name, rows in tables.items():
        header = export.tsv_text(name, rows).split("\n")[0].split("\t")
        assert tuple(header) == export.PLAN_SCHEMAS[name]
        assert all(len(r) == len(header) and r[0] == pid for r in rows)
    (summary,) = tables["plan_summary"]
    cell = dict(zip(export.PLAN_SCHEMAS["plan_summary"], summary, strict=True))
    assert cell["n_eff_max"] == "inf" and cell["confirmation_power"] == ""
    assert (cell["plan"], cell["n_units"], cell["n_sim"]) == ("p1", "400", "0")
    assert cell["depth_can_reach_target"] == "TRUE"
    assert cell["power"] == export.fmt(result.power)
    assert cell["effect_fold"] == export.fmt(math.exp(0.4))
    assert cell["mde_fold"] == export.fmt(math.exp(result.mde))
    assert (cell["choice_R"], cell["choice_m"]) == (export.fmt(result.designs.design.R),
                                                    export.fmt(result.designs.design.m))
    expected = design.enumerate_designs(req.spec.design_space)
    assert [(r[1], r[2]) for r in tables["plan_designs"]] == [
        (export.fmt(d.R), export.fmt(d.m)) for d in expected]
    for r in tables["plan_designs"]:
        assert r[5] == ("TRUE" if float(r[4]) >= req.spec.power_target else "FALSE")
    chosen = [(r[1], r[2]) for r in tables["plan_designs"] if r[6] == "TRUE"]
    assert chosen == [(cell["choice_R"], cell["choice_m"])]
    rows = {r[1]: r for r in tables["plan_assumptions"]}
    assert list(rows) == list(result.assumptions)
    assert rows["beta"][2:] == ("inf", "user")
    assert rows["n_folds"][2:] == ("5", "default")
    assert rows["baseline"][2:] == ("0.25;0.25;0.25;0.25", "default")
    assert rows["effect_fold"][3] == "derived"
    assert rows["replicates_affect_power"][2] == "FALSE"


def test_dp07_preset_marks_the_assumptions():
    raw = complete()
    raw["plan"]["preset"] = "placeholder"
    del raw["scenario"]["beta"], raw["scenario"]["depth_spread"]
    tables, _, _ = _tables(raw)
    rows = {r[1]: r for r in tables["plan_assumptions"]}
    assert rows["beta"][3] == rows["depth_spread"][3] == "preset:placeholder"
    assert rows["baseline"][2:] == ("0.25;0.25;0.25;0.25", "preset:placeholder")
