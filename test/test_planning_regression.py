"""Experiment planning v1: the analysis path is untouched (planning spec section 9, RG-02 to
RG-06; D-1). RG-01 is the rest of the suite passing.

RG-02, RG-05 and RG-06 compare against snapshots taken before any planning code existed
(test/planning_snapshots.py).
"""
from __future__ import annotations

import re

import pytest

import core
import planning_snapshots as snap
from test_data_boundary import _imports, _modules

PLANNING = ("core.scenario", "core.prospective")


def _core_imports() -> dict[str, set[str]]:
    """core module -> the core modules it imports (at any level), by module name. The package
    itself (`from . import __version__`) is not a module of any layer and is left out."""
    found = {rel.removesuffix(".__init__"): (path, package)
             for path, rel, package in _modules("core")}
    out = {}
    for name, (path, package) in found.items():
        targets = set()
        for imported, _ in _imports(path, package):
            while imported not in found and "." in imported:     # core.models.GLM -> core.models
                imported = imported.rsplit(".", 1)[0]
            if imported in found and imported not in (name, "core"):
                targets.add(imported)
        out[name] = targets
    return out


def _closure(graph: dict[str, set[str]], start: str) -> set[str]:
    seen, stack = set(), [start]
    while stack:
        for nxt in graph[stack.pop()]:
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    return seen


def _layers() -> dict[str, int]:
    """The layer list of core/__init__.py: top-level module name -> layer."""
    out = {}
    listed = re.findall(r"^ {4}(\d) (.+)$", core.__doc__ or "", flags=re.MULTILINE)
    for layer, names in listed:
        for name in names.split(", "):
            out[name.split(" ")[0]] = int(layer)
    return out


def test_rg02_signatures_frozen():
    assert snap.signatures() == snap.load("signatures")


def test_rg03_planner_never_reaches_planning_modules():
    reached = _closure(_core_imports(), "core.planner")
    assert reached, "the import graph is empty"
    assert "core.forecast" in reached
    assert reached.isdisjoint(PLANNING)


@pytest.mark.parametrize("module, layer, highest", [("core.scenario", 3, 3),
                                                     ("core.prospective", 6, 5)])
def test_rg04_planning_modules_follow_the_layers(module, layer, highest):
    """core.scenario imports from layers 0 to 3, core.prospective from 0 to 5, never planner."""
    layers, graph = _layers(), _core_imports()
    assert layers[module.removeprefix("core.")] == layer
    targets = {t.removeprefix("core.").split(".")[0] for t in graph[module]}
    assert {t: layers[t] for t in targets if layers[t] > highest} == {}
    assert "core.planner" not in graph[module]


def test_rg04_layer_list_names_both_entry_points():
    layers = _layers()
    assert layers["scenario"] == 3
    assert layers["planner"] == layers["prospective"] == 6
    assert "`planner` (analyse" in core.__doc__
    assert "`prospective` (plan" in core.__doc__


def test_rg05_hashes_stable():
    import core.types as t
    assert {"Scenario", "PlanSpec"} <= set(t._REGISTRY)
    assert snap.hashes() == snap.load("hashes")


def test_rg06_results_stable():
    assert snap.results() == snap.load("results")
