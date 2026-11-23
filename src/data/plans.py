"""Layer 4: plan requests (experiment planning v1).

A plan file (TOML) or the same tables as JSON become one `PlanRequest`: a validated
`core.types.Scenario` and `PlanSpec`, with the source of every value ("user", "preset:<name>"
or "default"). The shape quantities the core holds no default for (beta, depth_spread) come
from the user or from a labelled preset, never from a silent default (D-2).

From the core it imports only `core.types`.

    [plan]          id (required), preset
    [scenario]      the Scenario fields; n_units, n_bins, n_replicates, reads_per_library,
                    prevalence required; beta and depth_spread unless a preset gives them
    [question]      effect (required), alpha, power_target, n_sim, seed
    [design_space]  replicates, depth_multipliers
    [prices]        per_library, per_million_reads
"""
from __future__ import annotations

import dataclasses
import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from core.types import FrozenMap, InvalidPlan, PlanSpec, Scenario, content_hash

from . import manifest
from .contracts import ManifestError

PLAN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}\Z")
PRESET_FIELDS = ("beta", "depth_spread", "baseline")     # what a preset fills
REQUIRED_WITHOUT_PRESET = ("beta", "depth_spread")


@dataclass(frozen=True)
class Preset:
    """Values of the shape quantities for one kind of experiment, with where they come from."""
    name: str
    beta: float
    depth_spread: float
    baseline: tuple | None
    source: str                    # where the values come from, shown with every result
    placeholder: bool              # True: a guess, not measured


PRESETS: Mapping[str, Preset] = FrozenMap({"placeholder": Preset(
    name="placeholder", beta=50.0, depth_spread=1.0, baseline=None, placeholder=True,
    source=("Placeholder: beta set below the Sensor-seq estimate of about 66; "
            "depth spread a guess (90th to 10th percentile ratio about 13). "
            "Replace with measured presets."))})


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_number(v: Any) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool)


def _list_of(ok: Callable[[Any], bool]) -> Callable[[Any], bool]:
    return lambda v: isinstance(v, list | tuple) and all(ok(x) for x in v)


INFINITY = ("inf", "Infinity")          # how TOML text and JSON may write an infinite beta
# The JSON type of every value, as (rule, check), before any dataclass sees it.
_INT = ("an integer", _is_int)
_NUMBER = ("a number", _is_number)
_KINDS: Mapping[str, Mapping[str, tuple[str, Callable[[Any], bool]]]] = {
    "plan": {"id": ("a string", lambda v: isinstance(v, str)),
             "preset": ("a string", lambda v: isinstance(v, str))},
    "scenario": {"n_units": _INT, "n_bins": _INT, "n_replicates": _INT,
                 "reads_per_library": _NUMBER, "depth_spread": _NUMBER,
                 "beta": ('a number, inf or "Infinity"', lambda v: _is_number(v)
                          or v in INFINITY),
                 "prevalence": _NUMBER,
                 "baseline": ("a list of numbers", lambda v: v is None
                              or _list_of(_is_number)(v)),
                 "n_folds": _INT, "seed": _INT},
    "question": {"effect": _NUMBER, "alpha": _NUMBER, "power_target": _NUMBER,
                 "n_sim": _INT, "seed": _INT},
    "design_space": {"replicates": ("a list of integers", _list_of(_is_int)),
                     "depth_multipliers": ("a list of numbers", _list_of(_is_number))},
    "prices": {"per_library": _NUMBER, "per_million_reads": _NUMBER},
}


def _defaults(cls: type) -> dict[str, Any]:
    out = {}
    for f in dataclasses.fields(cls):
        if f.default is not dataclasses.MISSING:
            out[f.name] = f.default
        elif f.default_factory is not dataclasses.MISSING:
            out[f.name] = f.default_factory()
    return out


_SPEC_DEFAULTS = _defaults(PlanSpec)
# Each table's keys and their defaults (dataclasses.MISSING: required).
TABLES: Mapping[str, Mapping[str, Any]] = FrozenMap({
    "plan": {"id": dataclasses.MISSING, "preset": None},
    "scenario": {name: _defaults(Scenario).get(name, dataclasses.MISSING)
                 for name in _KINDS["scenario"]},
    "question": {name: _SPEC_DEFAULTS.get(name, dataclasses.MISSING)
                 for name in _KINDS["question"]},
    "design_space": dict(_SPEC_DEFAULTS["design_space"]),
    "prices": dict(_SPEC_DEFAULTS["prices"]),
})
_SPEC_TABLES = ("question", "design_space", "prices")


@dataclass(frozen=True)
class PlanRequest:
    """A resolved plan: its [plan] id, the scenario and spec it asks about, where each value
    came from, and the preset named (None without one)."""
    id: str
    scenario: Scenario
    spec: PlanSpec
    sources: Mapping[str, str]     # "<table>.<field>" -> "user" | "preset:<name>" | "default"
    preset: str | None


def _structure(raw: Mapping, problems: list[str]) -> dict[str, Mapping]:
    """Steps 1 and 3: the known tables that are mappings; an unknown table or key, a table that
    is not a mapping and a value of the wrong type are problems."""
    tables = {}
    for name, table in raw.items():
        if name not in _KINDS:
            problems.append(f"{name}: unknown table; tables: {', '.join(_KINDS)}")
        elif not isinstance(table, Mapping):
            problems.append(f"{name}: must be a table")
        else:
            tables[name] = table
            for key, value in table.items():
                if key not in _KINDS[name]:
                    problems.append(f"{name}.{key}: unknown key")
                elif name != "plan" and not _KINDS[name][key][1](value):
                    problems.append(f"{name}.{key}: must be {_KINDS[name][key][0]}, "
                                    f"got {value!r}")
    return tables


def _values(name: str, given: Mapping, preset: Preset | None, preset_named: bool,
            sources: dict[str, str], problems: list[str]) -> dict[str, Any]:
    """Step 4: each value of a table from the request, then the preset (scenario shape fields
    only), then the default; a required value none of them gives is a problem."""
    out = {}
    for key, default in TABLES[name].items():
        if key in given:
            out[key], sources[f"{name}.{key}"] = given[key], "user"
        elif name == "scenario" and key in PRESET_FIELDS and preset is not None:
            out[key], sources[f"{name}.{key}"] = getattr(preset, key), f"preset:{preset.name}"
        elif default is not dataclasses.MISSING:
            out[key], sources[f"{name}.{key}"] = default, "default"
        elif not (preset_named and key in REQUIRED_WITHOUT_PRESET):
            without = " without a preset" if key in REQUIRED_WITHOUT_PRESET else ""
            problems.append(f"{name}.{key}: required{without}")
    return out


def _spec_path(violation: str) -> str:
    """A PlanSpec violation under its table: design_space.* and prices.* name theirs, every
    other field is in [question]."""
    if violation.startswith(("design_space", "prices")):
        return violation
    return f"question.{violation}"


def _construct(make: Callable[[], Any], path: Callable[[str], str],
               problems: list[str]) -> Any:
    """Step 5: the dataclass, or None with its violations under their paths."""
    try:
        return make()
    except InvalidPlan as err:
        problems += [path(v) for v in err.violations]
        return None


def resolve(raw: Mapping) -> PlanRequest:
    """The PlanRequest of a plan file's tables. InvalidPlan lists every problem, each prefixed
    by its path ("scenario.beta: required without a preset"); Scenario and PlanSpec are both
    attempted, so one call reports the problems of both."""
    problems: list[str] = []
    tables = _structure(raw, problems)

    def broken(name: str) -> bool:
        """A table given but not a mapping (already a problem)."""
        return name in raw and name not in tables

    def failed(names: tuple[str, ...]) -> bool:
        """Whether any of these tables is broken, has a problem, or lacks a required value
        (left out because an unknown preset was named)."""
        return any(broken(name) for name in names) or any(
            p.startswith(tuple(f"{name}." for name in names)) for p in problems) or (
            "scenario" in names and preset_name is not None and preset is None)

    plan = tables.get("plan", {})
    given_id = plan.get("id")
    if given_id is None and not broken("plan"):
        problems.append("plan.id: required")
    elif given_id is not None and not (isinstance(given_id, str) and PLAN_ID.match(given_id)):
        problems.append(f"plan.id: must match {PLAN_ID.pattern[:-2]}, got {given_id!r}")
    preset_name = plan.get("preset")
    preset = PRESETS.get(preset_name) if isinstance(preset_name, str) else None
    if preset_name is not None and preset is None:
        problems.append(f"plan.preset: unknown preset {preset_name!r}; presets: "
                        f"{', '.join(PRESETS)}")

    sources: dict[str, str] = {}
    scenario = {} if broken("scenario") else _values(
        "scenario", tables.get("scenario", {}), preset, preset_name is not None, sources,
        problems)
    spec = {name: _values(name, tables.get(name, {}), None, False, sources, problems)
            for name in _SPEC_TABLES if not broken(name)}
    if scenario.get("beta") in INFINITY:
        scenario["beta"] = math.inf
    built = None if failed(("scenario",)) else _construct(
        lambda: Scenario(**scenario), lambda v: f"scenario.{v}", problems)
    question = spec.get("question", {})
    asked = None if failed(_SPEC_TABLES) else _construct(
        lambda: PlanSpec(**question, design_space=spec["design_space"], prices=spec["prices"]),
        _spec_path, problems)
    if problems:
        raise InvalidPlan(problems)
    return PlanRequest(id=given_id, scenario=built, spec=asked, sources=FrozenMap(sources),
                       preset=preset_name)


def load(path: str) -> PlanRequest:
    """`resolve` of a plan file; ManifestError if it cannot be read or is not valid TOML."""
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError as err:
        raise ManifestError([f"cannot read plan file {path}: {err}"]) from None
    return resolve(manifest.parse(text))


def plan_id(req: PlanRequest) -> str:
    """The first 12 hex characters of the content hash of (scenario, spec): equal for equal
    questions, whatever the [plan] id or key order."""
    return content_hash((req.scenario, req.spec))[:12]
