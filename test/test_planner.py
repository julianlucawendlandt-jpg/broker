"""Layer 6: core.planner (PL-01 to PL-05).

Plan nodes and ResultSet outcomes are keyed (task, hypothesis), hypothesis None for the global
tasks T1, T2, T3 and T8. Precondition entries have `.action` ("RUN" or "SKIP") and `.reason`.
"""
from __future__ import annotations

import dataclasses

import pytest

import inputs
from core import forecast, planner
from core import types as t

H = "pause"
GLOBAL = ("T1", "T2", "T3", "T8")
PER_H = ("T4", "T5", "T6", "T7", "T9", "T10", "T11")
EDGES = {  # task -> tasks it waits for
    "T3": {"T1"}, "T8": {"T1"}, "T4": {"T1", "T2"}, "T5": {"T4"}, "T6": {"T3"},
    "T7": {"T1", "T2", "T3"}, "T10": {"T4", "T5", "T6", "T7", "T8", "T9"},
    "T11": {"T3", "T6", "T10"},
}


def _node(task, h=H):
    return (task, None if task in GLOBAL else h)


def _small(seed=0):
    ds, _ = inputs.synthetic(N=100, U=50, seed=1)
    return ds, inputs.spec(n_perm=19, n_sim=20, n_boot=50, bin_widths=(1, 2),
                           depth_fractions=(1.0, 0.5), seed=seed)


def test_pl01_plan_has_every_task_and_edge():
    ds, spec = _small()
    plan = planner.build_plan(ds, spec, planner.check_preconditions(ds, spec))
    assert set(plan.nodes) == {_node(task) for task in GLOBAL + PER_H}
    assert len(plan.nodes) == 11
    for task, deps in EDGES.items():
        for dep in deps:
            assert (_node(dep), _node(task)) in set(plan.edges), f"{dep} -> {task} missing"


def _topological(nodes, edges, reverse):
    """Kahn's algorithm, breaking ties by sorted (or reverse-sorted) node keys."""
    remaining, order = set(nodes), []
    while remaining:
        ready = [n for n in remaining if not any(a in remaining for a, b in edges if b == n)]
        pick = sorted(ready, key=str, reverse=reverse)[0]
        order.append(pick)
        remaining.remove(pick)
    return tuple(order)


@pytest.mark.slow
def test_pl01_any_topological_order_gives_the_same_result():
    ds, spec = _small()
    plan = planner.build_plan(ds, spec, planner.check_preconditions(ds, spec))
    results = []
    for reverse in (False, True):
        ordered = dataclasses.replace(plan, nodes=_topological(plan.nodes, plan.edges, reverse))
        results.append(planner.assemble(planner.execute(ordered, ds, spec), ds, spec))
    assert results[0] == results[1]


def test_pl02_preconditions_with_one_replicate():
    ds = inputs.tiny(replicates=("R1",))
    pre = planner.check_preconditions(ds, inputs.tiny_spec())
    expected = {
        "T1": ("RUN", None), "T2": ("RUN", None), "T10": ("RUN", None),
        "T3": ("SKIP", "NO_CROSS_PAIR"), "T4": ("SKIP", "NO_CROSS_PAIR"),
        "T5": ("SKIP", "NO_CROSS_PAIR"), "T8": ("SKIP", "NO_CROSS_PAIR"),
        "T6": ("SKIP", "NO_DISPERSION"), "T7": ("SKIP", "NO_DISPERSION"),
        "T11": ("SKIP", "NO_DISPERSION"), "T9": ("SKIP", "NO_MECHANISTIC_MODEL"),
    }
    for task, (action, reason) in expected.items():
        entry = pre[_node(task, "h1")]
        assert (entry.action, entry.reason) == (action, reason), task


def test_pl03_unknown_hypothesis_is_refused_before_execution(monkeypatch):
    calls = []
    monkeypatch.setattr(planner, "execute", lambda *a, **k: calls.append(a))
    with pytest.raises(t.InvalidSpec, match="stop"):
        planner.run(inputs.tiny(), inputs.tiny_spec(hypotheses=("stop",)))
    assert calls == []


@pytest.mark.slow
def test_pl04_failure_is_isolated(monkeypatch):
    ds, spec = _small()
    reference = planner.run(ds, spec)

    def broken(*args, **kwargs):
        raise RuntimeError("forecast forced to fail")

    original = forecast.forecast
    monkeypatch.setattr(forecast, "forecast", broken)
    if getattr(planner, "forecast", None) is original:     # `from core.forecast import forecast`
        monkeypatch.setattr(planner, "forecast", broken)
    rs = planner.run(ds, spec)
    assert rs.outcomes[_node("T6")].status == "FAILED"
    t11 = rs.outcomes[_node("T11")]
    assert (t11.status, t11.reason) == ("SKIPPED", "UPSTREAM_FAILED")
    for task in ("T4", "T5", "T7", "T8", "T10"):
        assert rs.outcomes[_node(task)].status == "RAN", task
    assert rs.outcomes[_node("T10")].value == reference.outcomes[_node("T10")].value


@pytest.mark.slow
def test_pl05_runs_are_deterministic_and_seeded():
    ds, spec = _small()
    a, b = planner.run(ds, spec), planner.run(ds, spec)
    assert a == b
    assert a.provenance == b.provenance
    c = planner.run(ds, _small(seed=1)[1])
    nul_a, nul_c = a.outcomes[_node("T5")].value, c.outcomes[_node("T5")].value
    assert nul_a.g_obs == nul_c.g_obs
    assert list(nul_a.g_null) != list(nul_c.g_null)
    assert a.outcomes[_node("T7")].value != c.outcomes[_node("T7")].value


@pytest.mark.slow
def test_pl06_on_event_reports_every_outcome_in_plan_order():
    ds, spec = _small()
    plan = planner.build_plan(ds, spec, planner.check_preconditions(ds, spec))
    seen = []
    rs = planner.run(ds, spec, on_event=seen.append)
    assert len(seen) == 11
    assert [(o.task, o.hypothesis) for o in seen] == list(plan.nodes)
    for o in seen:
        assert o == rs.outcomes[(o.task, o.hypothesis)]


@pytest.mark.slow
def test_pl07_on_event_never_changes_results():
    ds, spec = _small()

    def raising(outcome):
        raise RuntimeError("observer broke")

    plain = planner.run(ds, spec)
    assert planner.run(ds, spec, on_event=lambda o: None) == plain
    assert planner.run(ds, spec, on_event=raising) == plain
