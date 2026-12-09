"""Study configuration (SPEC 12.1): load a YAML file, validate it and collect every problem.

On MAIN every field that the pilot fills at lock (delta_star, kappa, sklearn_version,
compute.cpu_hours_max) must be set. On SMOKE and PILOT delta_star may be null: it is then
computed from the stage's own units (delta_star_rel x median U(full) per cell), as the pilot
does for the main stage.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .framework import FrozenMap
from .types import CLASSIFICATION, REGRESSION, STAGES

TASK_SOURCES = ("synthetic", "covtype", "california_housing")
FAMILIES = ("M1", "M2", "M3")
SYNTHETIC_TASKS = ("T1", "T2")


class ConfigError(ValueError):
    """Every problem found in a configuration file."""

    def __init__(self, problems: list[str]):
        self.problems = tuple(problems)
        super().__init__("invalid configuration:\n  " + "\n  ".join(problems))


@dataclass(frozen=True, eq=False)
class TaskSpec:
    name: str
    source: str
    kind: str
    train: int
    shards: int
    shard_size: int
    audit: int | str            # an integer, or "rest"
    null: int = 0


@dataclass(frozen=True, eq=False)
class StudyConfig:
    path: Path
    text: str                   # the file as read (its sha256 goes into provenance and the lock)
    study: str
    stage: str
    root_seed: int
    alpha: float
    power_target: float
    delta_star_rel: float
    delta_star: Mapping         # "T1/M2" -> float or None
    kappa: Mapping              # "T1" -> float or None
    replicates: int
    n_decision: int
    n_oracle: int
    n_aa: int
    s0: int
    looks: tuple
    futility_power: float
    tasks: Mapping              # name -> TaskSpec, in file order
    redundant_exact: int
    redundant_rho: tuple
    families: tuple
    d3_families: tuple
    d3_k: int
    inflation_max: float
    link_corr: float
    null_loading: float
    ambiguity_se: float
    analysis: Mapping
    data_home: str
    download: bool
    sklearn_version: str | None
    workers: int
    cpu_hours_max: float | None

    @property
    def cells(self) -> list[str]:
        return [f"{t}/{f}" for t in self.tasks for f in self.families]

    def delta_star_for(self, cell: str) -> float | None:
        v = self.delta_star.get(cell)
        return None if v is None else float(v)


ANALYSIS_KEYS = ("n_flip", "n_boot", "ni_margin", "seed_cap_h3", "validity_tol", "v2_tol",
                 "calib_tau", "se_target", "max_replicates")


def _get(d: Mapping, key: str, problems: list[str], where: str = "") -> Any:
    if not isinstance(d, Mapping) or key not in d:
        problems.append(f"{where}{key}: missing")
        return None
    return d[key]


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v: Any) -> bool:
    return (isinstance(v, int | float) and not isinstance(v, bool)
            and math.isfinite(float(v)))


def load(path: str | Path, strict: bool = True) -> StudyConfig:
    """Read and validate `path`. strict=False skips the MAIN completeness checks (used to read
    main.yaml's sizes before lock, for the G-5 projection)."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    raw = yaml.safe_load(text)
    problems: list[str] = []
    if not isinstance(raw, Mapping):
        raise ConfigError([f"{path}: not a mapping"])
    stage = raw.get("stage")
    if stage not in STAGES:
        problems.append(f"stage: {stage!r} not in {STAGES}")

    def num(key: str, low: float, high: float, d: Mapping = raw, where: str = "",
            open_low: bool = True) -> float:
        v = _get(d, key, problems, where)
        if v is None:
            return math.nan
        if not _is_num(v) or not ((low < v) if open_low else (low <= v)) or not v <= high:
            problems.append(f"{where}{key}: {v!r} not in {'(' if open_low else '['}{low}, {high}]")
            return math.nan
        return float(v)

    def integer(key: str, low: int, d: Mapping = raw, where: str = "") -> int:
        v = _get(d, key, problems, where)
        if v is None:
            return 0
        if not _is_int(v) or v < low:
            problems.append(f"{where}{key}: {v!r} is not an integer >= {low}")
            return 0
        return int(v)

    root_seed = integer("root_seed", 0)
    alpha = num("alpha", 0.0, 0.5)
    power_target = num("power_target", 0.0, 0.999)
    delta_star_rel = num("delta_star_rel", 0.0, 1.0)
    replicates = integer("replicates", 1)
    futility_power = num("futility_power", 0.0, 1.0, open_low=False)

    seeds = _get(raw, "seeds", problems) or {}
    n_decision = integer("decision", 2, seeds, "seeds.")
    n_oracle = integer("oracle", 2, seeds, "seeds.")
    n_aa = integer("aa", 2, seeds, "seeds.")
    s0 = integer("s0", 2, seeds, "seeds.")
    looks = tuple(seeds.get("looks") or ())
    if not looks or not all(_is_int(v) for v in looks) or list(looks) != sorted(set(looks)):
        problems.append(f"seeds.looks: {looks!r} is not an increasing list of integers")
    elif looks[-1] != n_decision or looks[0] < 2:
        problems.append(f"seeds.looks: must start at >= 2 and end at seeds.decision "
                        f"({n_decision}), got {list(looks)}")
    for name, n in (("decision", n_decision), ("oracle", n_oracle), ("aa", n_aa)):
        if n > 100:
            problems.append(f"seeds.{name}: at most 100 (the seed streams are 100 apart)")
    if s0 > n_decision:
        problems.append(f"seeds.s0: {s0} exceeds seeds.decision {n_decision}")

    families = tuple(raw.get("families") or ())
    if not families or any(f not in FAMILIES for f in families) or len(set(families)) != len(
            families):
        problems.append(f"families: {list(families)!r} must be distinct names from {FAMILIES}")

    tasks: dict[str, TaskSpec] = {}
    raw_tasks = _get(raw, "tasks", problems) or {}
    if not isinstance(raw_tasks, Mapping) or not raw_tasks:
        problems.append("tasks: must be a non-empty mapping")
        raw_tasks = {}
    for name, t in raw_tasks.items():
        where = f"tasks.{name}."
        if name not in ("T1", "T2", "T3", "T4"):
            problems.append(f"tasks.{name}: unknown task (T1..T4)")
            continue
        if not isinstance(t, Mapping):
            problems.append(f"tasks.{name}: not a mapping")
            continue
        source = t.get("source")
        expected = {"T1": "synthetic", "T2": "synthetic", "T3": "covtype",
                    "T4": "california_housing"}[name]
        if source != expected:
            problems.append(f"{where}source: {source!r}, expected {expected!r}")
        kind = t.get("kind")
        expected_kind = {"T1": CLASSIFICATION, "T2": REGRESSION, "T3": CLASSIFICATION,
                         "T4": REGRESSION}[name]
        if kind != expected_kind:
            problems.append(f"{where}kind: {kind!r}, expected {expected_kind!r}")
        audit = t.get("audit")
        if not (_is_int(audit) and audit >= 2) and audit != "rest":
            problems.append(f"{where}audit: {audit!r} is not an integer >= 2 or 'rest'")
        if audit == "rest" and source == "synthetic":
            problems.append(f"{where}audit: 'rest' needs a real-data source")
        # YAML reads an unquoted `null:` key (SPEC 12.1) as the null value, so the key arrives
        # as None, not "null". Accept both spellings.
        null = t["null"] if "null" in t else t.get(None, 0)
        if source == "synthetic" and null not in (0, None):
            problems.append(f"{where}null: synthetic tasks have native nulls z11-z16")
        if not _is_int(null if null is not None else 0) or (null or 0) < 0:
            problems.append(f"{where}null: {null!r} is not an integer >= 0")
        if "optional" in t:
            # Revision 2: a task that silently drops out when its data are missing makes the
            # golden files depend on the machine. Every listed task is required.
            problems.append(f"{where}optional: no longer supported; every listed task is "
                            "required")
        tasks[name] = TaskSpec(name=name, source=str(source), kind=str(kind),
                               train=integer("train", 10, t, where),
                               shards=integer("shards", 1, t, where),
                               shard_size=integer("shard_size", 2, t, where),
                               audit=audit if audit == "rest" else int(audit or 0),
                               null=int(null or 0))
        if tasks[name].shards and n_decision and tasks[name].shards != n_decision:
            problems.append(f"{where}shards: {tasks[name].shards} must equal seeds.decision "
                            f"({n_decision}): decision seed s uses shard V_s")

    red = _get(raw, "redundant", problems) or {}
    redundant_exact = integer("exact", 0, red, "redundant.")
    if redundant_exact > 1:
        problems.append("redundant.exact: at most 1 exact copy is supported")
    rho = tuple(red.get("rho") or ())
    if not all(_is_num(r) and 0 < r < 1 for r in rho):
        problems.append(f"redundant.rho: {list(rho)!r} must be numbers in (0, 1)")

    d3 = _get(raw, "d3", problems) or {}
    d3_families = tuple(d3.get("families") or ())
    if any(f not in families for f in d3_families):
        problems.append(f"d3.families: {list(d3_families)!r} must be among families")
    if any(f == "M1" for f in d3_families):
        problems.append("d3.families: M1 has no search space (SPEC 12.2)")
    d3_k = integer("k", 2, d3, "d3.")

    ident = _get(raw, "identifiability", problems) or {}
    inflation_max = num("inflation_max", 1.0, 1e12, ident, "identifiability.")
    link_corr = num("link_corr", 0.0, 1.0, ident, "identifiability.")
    null_loading = num("null_loading", 0.0, 1.0, ident, "identifiability.")
    oracle = _get(raw, "oracle", problems) or {}
    ambiguity_se = num("ambiguity_se", 0.0, 100.0, oracle, "oracle.")

    analysis = _get(raw, "analysis", problems) or {}
    for k in ANALYSIS_KEYS:
        if k not in analysis:
            problems.append(f"analysis.{k}: missing")
    for k in ("n_flip", "n_boot", "seed_cap_h3", "max_replicates"):
        if k in analysis and not (_is_int(analysis[k]) and analysis[k] >= 1):
            problems.append(f"analysis.{k}: {analysis[k]!r} is not an integer >= 1")
    for k in ("ni_margin", "validity_tol", "v2_tol", "calib_tau", "se_target"):
        if k in analysis and not (_is_num(analysis[k]) and analysis[k] >= 0):
            problems.append(f"analysis.{k}: {analysis[k]!r} is not a number >= 0")

    delta_star = dict(raw.get("delta_star") or {})
    kappa = dict(raw.get("kappa") or {})
    for cell, v in delta_star.items():
        if v is not None and not (_is_num(v) and v > 0):
            problems.append(f"delta_star.{cell}: {v!r} is not a positive number")
    for t, v in kappa.items():
        if v is not None and not (_is_num(v) and v > 0):
            problems.append(f"kappa.{t}: {v!r} is not a positive number")
    for t in tasks:
        if t in SYNTHETIC_TASKS and kappa.get(t) is None and (stage != "MAIN" or strict):
            problems.append(f"kappa.{t}: needed to generate the synthetic data"
                            + (" (set at lock)" if stage == "MAIN" else
                               " (the pilot's starting value)"))

    compute = _get(raw, "compute", problems) or {}
    workers = integer("workers", 1, compute, "compute.")
    cpu_hours_max = compute.get("cpu_hours_max")
    if cpu_hours_max is not None and not (_is_num(cpu_hours_max) and cpu_hours_max > 0):
        problems.append(f"compute.cpu_hours_max: {cpu_hours_max!r} is not a positive number")
    sklearn_version = raw.get("sklearn_version")
    download = raw.get("download", False)
    if not isinstance(download, bool):
        problems.append(f"download: {download!r} is not true or false")

    if stage == "MAIN" and strict:
        for t in tasks:
            for f in families:
                if delta_star.get(f"{t}/{f}") is None:
                    problems.append(f"delta_star.{t}/{f}: null on MAIN (set at lock)")
        if sklearn_version is None:
            problems.append("sklearn_version: null on MAIN (set at lock)")
        if cpu_hours_max is None:
            problems.append("compute.cpu_hours_max: null on MAIN (set at lock, O-2)")
    if replicates and "max_replicates" in analysis and _is_int(analysis["max_replicates"]) \
            and replicates > analysis["max_replicates"]:
        problems.append(f"replicates: {replicates} exceeds analysis.max_replicates")

    if problems:
        raise ConfigError(problems)
    return StudyConfig(
        path=path, text=text, study=str(raw.get("study", "")), stage=str(stage),
        root_seed=root_seed, alpha=alpha, power_target=power_target,
        delta_star_rel=delta_star_rel, delta_star=FrozenMap(delta_star),
        kappa=FrozenMap(kappa), replicates=replicates, n_decision=n_decision,
        n_oracle=n_oracle, n_aa=n_aa, s0=s0, looks=tuple(int(v) for v in looks),
        futility_power=futility_power, tasks=FrozenMap(tasks),
        redundant_exact=redundant_exact, redundant_rho=tuple(float(r) for r in rho),
        families=families, d3_families=d3_families, d3_k=d3_k, inflation_max=inflation_max,
        link_corr=link_corr, null_loading=null_loading, ambiguity_se=ambiguity_se,
        analysis=FrozenMap(analysis), data_home=str(raw.get("data_home", "~/scikit_learn_data")),
        download=bool(download),
        sklearn_version=None if sklearn_version is None else str(sklearn_version),
        workers=workers,
        cpu_hours_max=None if cpu_hours_max is None else float(cpu_hours_max))
