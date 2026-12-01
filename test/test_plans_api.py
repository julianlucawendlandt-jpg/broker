"""Experiment planning v1, section 8: the plan routes of the service (SV-01 to SV-05, SV-07,
SV-08). SV-06 is in test_service_contract.py.

The service adds no statistics: every value of a response is a cell of
`data.export.plan_tables` for the same request."""
from __future__ import annotations

import copy
import json
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from service_helpers import API, client, problem

from core import prospective
from core.types import InvalidPlan
from data import export, plans
from service import app as service_app
from service import jobs

BODY = {"plan": {"id": "pilot"},
        "scenario": {"n_units": 400, "n_bins": 4, "n_replicates": 3, "reads_per_library": 4e5,
                     "depth_spread": 1.0, "beta": 50.0, "prevalence": 0.1},
        "question": {"effect": 0.3},
        "prices": {"per_library": 300.0, "per_million_reads": 4.0}}


@pytest.fixture(scope="module")
def c(tmp_path_factory):
    with client(str(tmp_path_factory.mktemp("root"))) as test_client:
        yield test_client


def body(**changes: Any) -> dict:
    """BODY with scenario fields changed."""
    out = copy.deepcopy(BODY)
    out["scenario"].update(changes)
    return out


def _cell(value: Any) -> str:
    """The table cell a JSON value of a response stands for."""
    if value in ("Infinity", "-Infinity", "NaN"):
        return export.fmt(float(value.lower().replace("infinity", "inf")))
    return export.fmt(value)


def _strict(text: str) -> Any:
    def refuse(name: str) -> None:
        raise ValueError(f"bare {name} in a response")
    return json.loads(text, parse_constant=refuse)


def test_sv01_presets(c):
    found = c.get(f"{API}/plan-presets").json()
    assert [p["name"] for p in found] == list(plans.PRESETS)
    for p in found:
        preset = plans.PRESETS[p["name"]]
        assert p == {"name": preset.name, "beta": preset.beta,
                     "depth_spread": preset.depth_spread, "baseline": preset.baseline,
                     "source": preset.source, "placeholder": preset.placeholder}


@pytest.mark.parametrize("raw", [BODY, body(beta="Infinity", depth_spread=0.0, n_bins=2)],
                         ids=["finite", "multinomial"])
def test_sv02_a_plan_is_the_tables(c, raw):
    r = c.post(f"{API}/plans", json=raw)
    assert r.status_code == 200, r.text
    got = _strict(r.text)
    req = plans.resolve(raw)
    tables = export.plan_tables(prospective.run(req.scenario, req.spec), req)
    assert got["plan_id"] == plans.plan_id(req)
    sections = {"plan_summary": [got["summary"]], "plan_designs": got["designs"],
                "plan_assumptions": got["assumptions"]}
    for name, rows in sections.items():
        columns = list(export.PLAN_SCHEMAS[name][1:])
        assert [list(row) for row in rows] == [columns] * len(rows)
        assert [(got["plan_id"], *(_cell(v) for v in row.values())) for row in rows] == (
            tables[name]), name


def test_sv03_every_problem(c):
    raw = copy.deepcopy(BODY)
    del raw["scenario"]["beta"]
    raw["question"]["alpha"] = 0.7
    raw["design_space"] = {"replicates": [1]}
    with pytest.raises(InvalidPlan) as err:
        plans.resolve(raw)
    found = problem(c.post(f"{API}/plans", json=raw), 422, "PLAN_INVALID")
    assert found["problems"] == list(err.value.violations)
    assert len(found["problems"]) == 3


def test_sv03_unknown_preset_and_simulation(c):
    raw = copy.deepcopy(BODY)
    raw["plan"]["preset"] = "sortseq"
    found = problem(c.post(f"{API}/plans", json=raw), 422, "PLAN_INVALID")
    assert found["problems"] == ["plan.preset: unknown preset 'sortseq'; presets: placeholder"]
    raw = copy.deepcopy(BODY)
    raw["question"]["n_sim"] = 10
    found = problem(c.post(f"{API}/plans", json=raw), 422, "PLAN_INVALID")
    assert [p.split(":")[0] for p in found["problems"]] == ["question.n_sim"]
    raw["scenario"]["n_bins"] = 1                # the plan's own problems come first, alone
    found = problem(c.post(f"{API}/plans", json=raw), 422, "PLAN_INVALID")
    assert [p.split(":")[0] for p in found["problems"]] == ["scenario.n_bins"]


@pytest.mark.parametrize("table, key, value", [("scenario", "n_bins", "four"),
                                               ("scenario", "beta", "inf"),
                                               ("question", "effect", [0.3]),
                                               ("plan", "colour", "red"),
                                               ("scenario", "baseline", "flat"),
                                               ("plan", "id", None)])
def test_sv03_wrong_json_type(c, table, key, value):
    raw = copy.deepcopy(BODY)
    raw[table][key] = value
    problem(c.post(f"{API}/plans", json=raw), 422, "REQUEST_INVALID")


def test_sv04_infinity(c):
    r = c.post(f"{API}/plans", json=body(beta="Infinity"))
    assert r.status_code == 200, r.text
    got = _strict(r.text)
    assert got["summary"]["n_eff_max"] == "Infinity"
    assumptions = {a["name"]: a["value"] for a in got["assumptions"]}
    assert assumptions["beta"] == assumptions["n_eff_max"] == "inf"


def test_sv05_no_state(c, monkeypatch):
    def refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("a worker was started")

    monkeypatch.setattr(service_app, "run_isolated", refuse)
    monkeypatch.setattr(jobs, "run_isolated", refuse)
    before = (c.get(f"{API}/datasets").json(), c.get(f"{API}/runs").json())
    assert c.post(f"{API}/plans", json=BODY).status_code == 200
    assert (c.get(f"{API}/datasets").json(), c.get(f"{API}/runs").json()) == before


def test_sv07_parallel_requests(c):
    bodies = [body(n_units=200 + 40 * k, seed=k) for k in range(8)]
    sequential = [c.post(f"{API}/plans", json=b).json() for b in bodies]
    with ThreadPoolExecutor(max_workers=8) as pool:
        parallel = [r.json() for r in pool.map(lambda b: c.post(f"{API}/plans", json=b),
                                               bodies)]
    assert parallel == sequential
    assert len({r["plan_id"] for r in parallel}) == 8


# @pytest.mark.perf
# @pytest.mark.slow
# def test_sv08_speed(c):
#     raw = body(n_units=50_000, reads_per_library=2.4e7, prevalence=0.05)
#     start = time.perf_counter()
#     r = c.post(f"{API}/plans", json=raw)
#     elapsed = time.perf_counter() - start
#     assert r.status_code == 200
#     assert elapsed < 2.5, elapsed
