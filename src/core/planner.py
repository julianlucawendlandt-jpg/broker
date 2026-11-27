"""Layer 6: the only entry point. Decide which tasks can run, run them in dependency order and
pack every outcome (including skips and failures) into one ResultSet.

Tasks: T1 bin maps, T2 folds, T3 dispersion, T8 resolution (once); per hypothesis T4 transfer,
T5 nulls, T6 forecast, T7 power, T9 identifiability, T10 verdict, T11 design. Nodes are keyed
(task, hypothesis), hypothesis None for the global tasks.

Evidence from held-out groups (AnalysisSpec.evidence = GROUPS, SC-47) needs no second
replicate: T4, T5 and T7 score held-out groups within each replicate, and T3 estimates the
concentration of group profiles (`dispersion.between_groups`). T6 and T11 forecast read depth
and libraries, which this evidence does not vary; they are SKIPPED(NOT_APPLICABLE). With
multiplicity HOLM, every T10 reads the p of every hypothesis; T10 nodes come after every T5 in
the plan's order (ORDER), so those are known when the first verdict is made. T5 then runs at
least enough permutations for the adjusted p to reach alpha (`permutations`, SC-48).
"""
from __future__ import annotations

import dataclasses
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from . import (__version__, binning, design, dispersion, folds, forecast, identifiability, models,
               nulls, power, resolution, rng, transfer, verdict)
from .types import (AnalysisSpec, Design, Feature, FrozenMap, InvalidSpec, ReplicatedCounts,
                    ResultSet, TaskOutcome)

GLOBAL = ("T1", "T2", "T3", "T8")
PER_HYPOTHESIS = ("T4", "T5", "T6", "T7", "T9", "T10", "T11")
DEPENDS = {"T1": (), "T2": (), "T3": ("T1",), "T8": ("T1",), "T4": ("T1", "T2"),
           "T5": ("T4",), "T6": ("T3",), "T7": ("T1", "T2", "T3"), "T9": (),
           "T10": ("T4", "T5", "T6", "T7", "T8", "T9"), "T11": ("T3", "T6", "T10")}
ORDER = ("T1", "T2", "T3", "T8", "T4", "T5", "T6", "T7", "T9", "T10", "T11")


@dataclass(frozen=True)
class Precondition:
    action: str                 # RUN or SKIP
    reason: str | None = None


RUN = Precondition("RUN")


def _skip(reason: str) -> Precondition:
    return Precondition("SKIP", reason)


# TODO: Why is this plan class randomly declared in planner.py?
@dataclass(frozen=True, eq=False)
class Plan:
    nodes: tuple                # (task, hypothesis), in execution (topological) order
    edges: tuple                # (dependency, dependant) pairs
    pre: Mapping                # node -> Precondition


def node(task: str, h: str | None) -> tuple[str, str | None]:
    return (task, None if task in GLOBAL else h)


def mechanistic_reference(ds: ReplicatedCounts, h: str) -> Mapping | None:
    """The mechanistic reference whose parameters include h: a mapping {"model", "parameters",
    "channels", "candidates"} (see docs/SPEC_CHANGES.md)."""
    for name in sorted(ds.mechanistic):
        ref = ds.mechanistic[name]
        if isinstance(ref, Mapping) and h in tuple(ref.get("parameters", ())):
            return ref
    return None


def plant(ds: ReplicatedCounts, spec: AnalysisSpec, h: str) -> dict | None:
    """The effect power and the forecast plant for hypothesis h, {component: coefficients}:
    spec.plants[h] (a component it omits gets zeros); for a single one-column feature without a
    plant, (delta_star,); else None (T6 and T7 are then SKIPPED(NO_PLANT))."""
    comps = spec.components(h)
    if h in spec.plants:
        given = spec.plants[h]
        return {c: np.asarray(given[c], dtype=np.float64) if c in given
                else np.zeros(ds.feature(c).n_columns) for c in comps}
    if len(comps) == 1 and ds.feature(comps[0]).n_columns == 1:
        return {comps[0]: np.array([float(spec.delta_star)])}
    return None


def used_features(spec: AnalysisSpec, h: str | None) -> tuple[str, ...]:
    """The features the tasks of hypothesis h use (the baseline covariates and h's components);
    the global tasks (h None) use the baseline covariates."""
    names = spec.baseline_covariates + (spec.components(h) if h is not None else ())
    return tuple(dict.fromkeys(names))


def with_values(ds: ReplicatedCounts, names: Sequence[str]) -> np.ndarray:
    """Per unit: whether it has a value of every named feature (CR-1)."""
    keep = np.ones(len(ds.units), dtype=bool)
    for name in names:
        keep &= ~ds.feature(name).missing
    return keep


def restricted(ds: ReplicatedCounts, keep: np.ndarray) -> ReplicatedCounts:
    """ds with only the units where `keep` holds (ds itself when it holds everywhere)."""
    if keep.all():
        return ds
    rows = np.flatnonzero(keep)

    def take(per_unit: Sequence[Any]) -> tuple:
        return tuple(per_unit[k] for k in rows)

    def features(group: Mapping[str, Feature]) -> dict:
        return {n: dataclasses.replace(f, values=take(f.values)) for n, f in group.items()}

    return ds.with_counts({key: take(arrays) for key, arrays in ds.counts.items()},
                          units=take(ds.units), covariates=features(ds.covariates),
                          hypotheses=features(ds.hypotheses),
                          strata={n: take(v) for n, v in ds.strata.items()})


def check_preconditions(ds: ReplicatedCounts, spec: AnalysisSpec) -> dict:
    """Precondition per node; raises InvalidSpec listing every missing name (a missing component
    is named with its bundle) and every plant whose length does not match its feature. The
    group and unit conditions of a hypothesis count only the units with a value of every
    feature it uses (CR-1); without any such unit, T6 and T11 are SKIPPED(NO_HELD_OUT_GROUP)
    too."""
    features = set(ds.hypotheses) | set(ds.covariates)
    missing = []
    for h in spec.hypotheses:
        comps = spec.components(h)
        missing += [repr(c) if comps == (h,) else f"{c!r} (component of {h!r})"
                    for c in comps if c not in features]
    missing += [repr(c) for c in spec.baseline_covariates if c not in features]
    if spec.strata is not None and spec.strata not in ds.strata:
        missing.append(repr(spec.strata))
    if missing:
        raise InvalidSpec("the dataset lacks " + ", ".join(missing))
    wrong = [f"plant of {h!r} for {c!r} has {len(v)} values, the feature "
             f"{ds.feature(c).n_columns} columns"
             for h in spec.hypotheses if h in spec.plants
             for c, v in spec.plants[h].items() if len(v) != ds.feature(c).n_columns]
    if wrong:
        raise InvalidSpec("; ".join(wrong))
    shape = shape_problems(ds, spec)
    if shape:
        raise InvalidSpec("; ".join(shape))
    groups = spec.evidence == "GROUPS"
    few = ds.n_independent < 2
    no_pair = few and not groups            # held-out evidence impossible (NO_CROSS_PAIR)
    pre: dict = {node("T1", None): RUN, node("T2", None): RUN}
    pre[node("T3", None)] = _skip("NO_CROSS_PAIR") if no_pair else RUN
    pre[node("T8", None)] = _skip("NO_CROSS_PAIR") if few else RUN
    for h in spec.hypotheses:
        keep = with_values(ds, used_features(spec, h))
        no_units = not keep.any()
        one_group = len({u.group for u, k in zip(ds.units, keep, strict=True) if k}) < 2 or (
            spec.n_folds is not None and spec.n_folds < 2)
        held_out = (_skip("NO_CROSS_PAIR") if no_pair else
                    _skip("NO_HELD_OUT_GROUP") if one_group else RUN)
        pre[node("T4", h)] = held_out
        pre[node("T5", h)] = held_out
        no_plant = plant(ds, spec, h) is None
        pre[node("T6", h)] = (_skip("NOT_APPLICABLE") if groups else
                              _skip("NO_DISPERSION") if few else
                              _skip("NOT_APPLICABLE") if spec.metric != "loglik" else
                              _skip("NO_PLANT") if no_plant else
                              _skip("NO_HELD_OUT_GROUP") if no_units else RUN)
        pre[node("T7", h)] = (_skip("NO_DISPERSION") if no_pair else
                              _skip("NO_HELD_OUT_GROUP") if one_group else
                              _skip("NO_PLANT") if no_plant else RUN)
        pre[node("T9", h)] = RUN if mechanistic_reference(ds, h) is not None else \
            _skip("NO_MECHANISTIC_MODEL")
        pre[node("T10", h)] = RUN
        pre[node("T11", h)] = (_skip("NOT_APPLICABLE") if groups else
                               _skip("NO_DISPERSION") if few else
                               _skip("NO_HELD_OUT_GROUP") if no_units else RUN)
    return pre


def shape_problems(ds: ReplicatedCounts, spec: AnalysisSpec) -> list[str]:
    """What the SC-47 options need of the units: under GROUPS, the units of a group share their
    length and anchor (their profiles are pooled and drawn together); under the UNITS null,
    every unit has the same length and anchor (values are swapped between units)."""
    out = []
    if spec.evidence == "GROUPS":
        shapes: dict[str, set] = {}
        for u in ds.units:
            shapes.setdefault(u.group, set()).add((u.length, u.anchor))
        mixed = sorted(g for g, s in shapes.items() if len(s) > 1)
        if mixed:
            out.append("evidence GROUPS needs the units of a group to share length and anchor; "
                       f"they differ in group(s) {', '.join(mixed[:5])}")
    if spec.null == "UNITS" and len({(u.length, u.anchor) for u in ds.units}) > 1:
        out.append("the UNITS null needs every unit to have the same length and anchor")
    return out


def build_plan(ds: ReplicatedCounts, spec: AnalysisSpec, pre: Mapping) -> Plan:
    """T1-T3 and T8 once, T4-T7 and T9-T11 per hypothesis; SKIP nodes are kept so they appear in
    the ResultSet. Nodes are listed in a topological order."""
    nodes = [node(t, None) for t in GLOBAL]
    nodes += [node(t, h) for h in spec.hypotheses for t in PER_HYPOTHESIS]
    edges = tuple((node(d, n[1]), n) for n in nodes for d in DEPENDS[n[0]])
    ordered = sorted(nodes, key=lambda n: (ORDER.index(n[0]), spec.hypotheses.index(n[1])
                                           if n[1] is not None else -1))
    return Plan(nodes=tuple(ordered), edges=edges, pre=FrozenMap(pre))


class _Context:
    """Objects shared between tasks of one run: models, one FitCache and one dataset per
    hypothesis. `data(h)` holds the units with a value of every feature h's tasks use (CR-1);
    the global tasks use `data(None)`."""

    def __init__(self, ds: ReplicatedCounts, spec: AnalysisSpec, outcomes: Mapping):
        self.ds, self.spec, self.outcomes = ds, spec, outcomes
        self._caches: dict = {}
        self._models: dict = {}
        self._data: dict = {}

    def data(self, h: str | None) -> ReplicatedCounts:
        if h not in self._data:
            self._data[h] = restricted(self.ds, with_values(self.ds, used_features(self.spec, h)))
        return self._data[h]

    def seed(self, task: str, h: str | None) -> int:
        return rng.derive_seed(self.spec.seed, task, "" if h is None else h)

    def cache(self, h: str | None) -> models.FitCache:
        return self._caches.setdefault(h, models.FitCache())

    def models(self, h: str) -> tuple[models.GLM, models.GLM]:
        """(baseline, candidate): the candidate adds every component of h."""
        if h not in self._models:
            cov, sd = self.spec.baseline_covariates, self.spec.prior_sd
            self._models[h] = (models.GLM(cov, [], sd),
                               models.GLM(cov, list(self.spec.components(h)), sd))
        return self._models[h]

    def plant(self, h: str) -> dict:
        found = plant(self.data(h), self.spec, h)
        assert found is not None, "T6 and T7 run only with a plant (NO_PLANT otherwise)"
        return found

    def value(self, task: str, h: str | None = None) -> Any:
        return self.outcomes[node(task, h)].value

    @property
    def bin_map(self) -> binning.BinMap:
        """The finest bin map of T1 (used by every task that scores counts)."""
        maps = self.value("T1")
        return maps[min(maps)]

    def base_fit(self, h: str) -> Any:
        """The baseline fitted on all independent replicates pooled."""
        return resolution.pooled_baseline(self.data(h), self.models(h)[0], self.cache(h))

    @property
    def observed_design(self) -> Design:
        return Design(R=self.ds.n_independent, m=1.0)

    def library_reads(self, h: str) -> float:
        """Mean reads per independent library over h's units."""
        ds = self.data(h)
        return float(np.mean([sum(int(y.sum()) for y in ds.counts[(r, "main")])
                              for r in ds.independent]))


def _t1(c: _Context, h: Any) -> Any:
    return FrozenMap({int(w): binning.bin_map(c.data(None).units, int(w))
                      for w in c.spec.bin_widths})


def _t2(c: _Context, h: Any) -> Any:
    return folds.assign(folds.group_totals(c.data(None)), c.spec.n_folds)


def _t3(c: _Context, h: Any) -> Any:
    s = c.spec
    if s.evidence == "GROUPS":
        ds = c.data(None)
        base = models.GLM(s.baseline_covariates, [], s.prior_sd)
        fit = resolution.pooled_baseline(ds, base, c.cache(None))
        probs = fit.position_probs(ds, [u.id for u in ds.units])
        return dispersion.between_groups(ds, probs, c.bin_map, s.min_total, s.n_boot,
                                         c.seed("T3", None))
    return dispersion.estimate(c.data(None), c.bin_map, s.min_total, s.n_boot,
                               c.seed("T3", None))


def _t8(c: _Context, h: Any) -> Any:
    s = c.spec
    base = models.GLM(s.baseline_covariates, [], s.prior_sd)
    return resolution.sweep(c.data(None), base, c.cache(None), s.bin_widths, s.depth_fractions,
                            s.agreement_threshold, s.min_total, s.n_boot, c.seed("T8", None))


def _t4(c: _Context, h: str) -> Any:
    base, cand = c.models(h)
    s = c.spec
    return transfer.run(c.data(h), h, base, cand, c.cache(h), c.value("T2"), c.bin_map, s.min_total,
                        s.n_boot, c.seed("T4", h), s.evidence)


def permutations(spec: AnalysisSpec) -> int:
    """T5's number of permutations (SC-48): spec.n_perm, raised under multiplicity HOLM until
    the smallest Holm-adjusted p the null can give, m / (n + 1) over the spec's m hypotheses,
    is at most alpha. Below that bound no hypothesis can pass, whatever the data."""
    n = spec.n_perm
    if spec.multiplicity == "HOLM":
        m = len(spec.hypotheses)
        while min(1.0, m * (1 / (n + 1))) > spec.alpha:      # the arithmetic of verdict.holm
            n = max(n + 1, math.ceil(m / spec.alpha) - 1)
    return n


def _t5(c: _Context, h: str) -> Any:
    base, cand = c.models(h)
    s = c.spec
    return nulls.run(c.data(h), h, base, cand, c.cache(h), c.value("T2"), c.bin_map, s.min_total,
                     s.strata, permutations(s), c.seed("T5", h), components=s.components(h),
                     null=s.null, evidence=s.evidence)


def _t6(c: _Context, h: str) -> Any:
    s = c.spec
    return forecast.forecast(c.data(h), c.base_fit(h), h, s.delta_star, c.value("T3").beta,
                             c.observed_design, s.metric, s.alpha,
                             components=s.components(h), plant=c.plant(h))


def _t7(c: _Context, h: str) -> Any:
    base, cand = c.models(h)
    s = c.spec
    if s.evidence == "GROUPS":
        return power.estimate_groups(template=c.data(h), base=c.base_fit(h), h=h,
                                     delta=s.delta_star, beta=c.value("T3").beta, baseline=base,
                                     candidate=cand, n_folds=s.n_folds, bin_map=c.bin_map,
                                     min_total=s.min_total, n_sim=s.n_sim, alpha=s.alpha,
                                     seed=c.seed("T7", h), plants=list(c.plant(h).items()))
    return power.estimate(template=c.data(h), base=c.base_fit(h), h=h, delta=s.delta_star,
                          beta=c.value("T3").beta, design=c.observed_design, baseline=base,
                          candidate=cand, n_folds=s.n_folds, bin_map=c.bin_map,
                          min_total=s.min_total, n_sim=s.n_sim, alpha=s.alpha,
                          seed=c.seed("T7", h), plants=list(c.plant(h).items()))


def _t9(c: _Context, h: str) -> Any:
    ds = c.data(h)
    ref = mechanistic_reference(ds, h)
    model, names = ref["model"], tuple(ref["parameters"])       # type: ignore[index]
    view = folds.make_view(ds, tuple(ds.independent), sorted(u.id for u in ds.units),
                           binning.bin_map(ds.units, 1), "main")
    theta = c.cache(h).get_or_fit(model, view).theta
    contrast = np.zeros(len(names))
    contrast[names.index(h)] = 1.0
    return identifiability.analyse(model, theta, c.library_reads(h),
                                   list(ref.get("channels", ())),       # type: ignore[union-attr]
                                   list(ref.get("candidates", ())),     # type: ignore[union-attr]
                                   {h: contrast}, c.spec.se_max)


def _t10(c: _Context, h: str) -> Any:
    tasks = ("T3", "T4", "T5", "T6", "T7", "T8", "T9")
    adjusted = None
    if c.spec.multiplicity == "HOLM":
        ran = {k: c.outcomes[node("T5", k)] for k in c.spec.hypotheses}
        p = {k: o.value.p for k, o in ran.items() if o.status == "RAN"}
        adjusted = verdict.holm(p).get(h)
    return verdict.decide(h, {t: c.outcomes.get(node(t, h)) for t in tasks}, c.spec,
                          feature=[c.data(h).feature(f) for f in c.spec.components(h)],
                          p_adjusted=adjusted)


def _t11(c: _Context, h: str) -> Any:
    s = c.spec
    beta, base, effect = c.value("T3").beta, c.base_fit(h), c.plant(h)

    def evaluator(d: Design) -> float:
        return forecast.forecast(c.data(h), base, h, s.delta_star, beta, d, s.metric, s.alpha,
                                 components=s.components(h), plant=effect).power

    return design.choose(s.design_space, s.prices, c.library_reads(h), evaluator,
                         s.power_target)


TASKS = {"T1": _t1, "T2": _t2, "T3": _t3, "T4": _t4, "T5": _t5, "T6": _t6, "T7": _t7,
         "T8": _t8, "T9": _t9, "T10": _t10, "T11": _t11}


def execute(plan: Plan, ds: ReplicatedCounts, spec: AnalysisSpec,
            on_event: Callable[[TaskOutcome], Any] | None = None) -> dict:
    """{node: TaskOutcome}, in the plan's order. Each task gets seed derive(spec.seed, task, h).
    A task that raises is FAILED with the exception text; its dependants are
    SKIPPED(UPSTREAM_FAILED), which takes precedence over an inherited skip reason and over
    T11's own condition; a dependant of a SKIPPED task is SKIPPED with the same reason. T10
    always runs and reads the skips. T11 is SKIPPED(RECOVERABLE) when T10 says RECOVERABLE.

    `on_event(outcome)` is called after each node's outcome is recorded (progress reporting,
    CR-3); an exception it raises is ignored and never changes an outcome."""
    outcomes: dict = {}
    ctx = _Context(ds, spec, outcomes)
    deps = {n: [a for a, b in plan.edges if b == n] for n in plan.nodes}
    for n in plan.nodes:
        task, h = n

        def done(status: str, value: Any = None, reason: str | None = None) -> None:
            outcomes[n] = TaskOutcome(task=task, hypothesis=h, status=status, value=value,  # noqa: B023,E501
                                      reason=reason)
            if on_event is not None:
                try:
                    on_event(outcomes[n])  # noqa: B023
                except Exception:   # noqa: BLE001 - a progress observer never changes results
                    pass

        pre = plan.pre[n]
        upstream = [outcomes[d] for d in deps[n]]
        if pre.action == "SKIP":
            done("SKIPPED", reason=pre.reason)
            continue
        if task != "T10":
            if any(o.status == "FAILED" or o.reason == "UPSTREAM_FAILED" for o in upstream):
                done("SKIPPED", reason="UPSTREAM_FAILED")
                continue
            skipped = [o for o in upstream if o.status == "SKIPPED"]
            if skipped:
                done("SKIPPED", reason=skipped[0].reason)
                continue
            if task == "T11" and outcomes[node("T10", h)].value.label == "RECOVERABLE":
                done("SKIPPED", reason="RECOVERABLE")
                continue
        try:
            done("RAN", value=TASKS[task](ctx, h))
        except Exception as err:            # noqa: BLE001 - isolate the failure, keep going
            done("FAILED", reason=f"{type(err).__name__}: {err}")
    return outcomes


def assemble(outcomes: Mapping, ds: ReplicatedCounts, spec: AnalysisSpec) -> ResultSet:
    """ResultSet with provenance (content hash of ds, hash of spec, core version)."""
    return ResultSet(provenance=FrozenMap({"dataset": ds.content_hash,
                                           "spec": spec.content_hash,
                                           "core_version": __version__}),
                     outcomes=FrozenMap(outcomes))

# TODO: fix variable names
def run(ds: ReplicatedCounts, spec: AnalysisSpec,
        on_event: Callable[[TaskOutcome], Any] | None = None) -> ResultSet:
    pre = check_preconditions(ds, spec)
    plan = build_plan(ds, spec, pre)
    return assemble(execute(plan, ds, spec, on_event), ds, spec)

