"""Calibration acceptance of the discovery schemes (discovery spec section 11) on synthetic data,
with the test doubles as discovery modules: null calibration NC-01 .. NC-04 and power control
PC-01, PC-02. Deviations in docs/DISCOVERY_SPEC_CHANGES.md.

Each run: fresh synthetic data (`discovery_draft.synthetic`), a discovery run, TopN(10,
include_weak) applied through `apply_run`, then the full analysis of the applied features
through the applied draft's adapter, so the exclusion rule (I-1) is the one the product uses:
the units outside the training-unit set are judged (blind: every unit). `insample`, the
harness's positive control, is judged on the units discovery used.

Marked `calibration` and `slow` (hours): `pytest -m calibration`. The NC tests write their
results to src/data/discovery/certification.json (`test_certification_record`, last).
`test_harness_smoke` (slow) runs the same path on small data.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import pytest
from scipy import stats

from core import planner
from data import assemble, manifest, specs
from data.adapters import base
from data.adapters.build import discover as disc
from data.adapters.build.drafts import data_dir
from data.adapters.load.adapter import SpecAdapter
from data.adapters.utils import spec as s
from data.adapters.utils.definition import FIXTURE_MANIFEST, read_definition
from data.adapters.utils.discovered import run_dir
from data.adapters.utils.discovery import DiscoveryModule
from data.adapters.utils.unitset import UnitSet
from data.discovery import registry
from discovery_draft import MOTIF, make_draft, synthetic

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
N_UNITS = 20_000
TOP = 10                            # TopN(10, include_weak=True)
ALPHA = 0.05
N_PERM = 199
R_NULL = 50                         # seeds per (discovery module, scheme)
R_POWER = 20
PC_DELTAS = (0.2, 0.3, 0.5)
PLANTED = f"kmer:{MOTIF}"
ORACLE, RANDOM = "test_planted_oracle", "test_random_kmer"


@dataclass(frozen=True)
class Outcome:
    """One calibration run: its stop reason and consumed share, and per applied candidate key
    its status and the verdict label of its feature."""
    stop: str
    fraction: float
    status: Mapping[str, str]
    labels: Mapping[str, str]


@dataclass(frozen=True)
class Rate:
    """False RECOVERABLE labels over n_runs x TOP judged features, with the 95 %
    Clopper-Pearson interval, and the share of runs with at least one (FWER)."""
    n_runs: int
    false: int
    p_hat: float
    ci: tuple[float, float]
    fwer: float


def module(name: str) -> DiscoveryModule:
    return registry.get_discovery_module(name, testing=True)


def evaluation_adapter(root: str, run_id: str, insample: bool) -> SpecAdapter:
    """The applied draft's adapter, checked in full (V-01 .. V-16). insample: its training-unit
    set emptied first, so the analysis judges the units discovery used (the leak NC-03 must
    detect); checked by V-01 .. V-05 only, as V-15 forbids insample in a draft."""
    if not insample:
        return SpecAdapter.from_definition(read_definition(root))
    with open(os.path.join(root, *run_dir(run_id).split("/"), disc.UNITS_FILE), "wb") as fh:
        fh.write(UnitSet(np.zeros(0, dtype=np.uint64)).to_bytes())
    definition = read_definition(root)
    return SpecAdapter(definition, s.check(definition.spec_text,
                                           logic_files=set(definition.logic)))


def verdicts(adapter: SpecAdapter, root: str, names: Sequence[str],
             analysis: Mapping[str, Any]) -> dict[str, str]:
    """The T10 label of each catalog entry in `names`: the full analysis of the discovery data
    built through `adapter`."""
    with base.override(adapter):
        m = manifest.load(os.path.join(data_dir(root), FIXTURE_MANIFEST))
        built = assemble.build(m)
        found = specs.build(built.dataset, built.catalog, adapter.analysis_defaults,
                            {**analysis, "hypotheses": list(names)})
    labels = {}
    for spec in found:
        rs = planner.run(built.dataset, spec)
        labels.update({h: rs.outcomes[("T10", h)].value.label for h in spec.hypotheses})
    return labels


def calibration_run(home: str, discovery_module: DiscoveryModule, scheme: str, seed: int, *,
                    delta: float = 0.0, n_units: int = N_UNITS,
                    schedule: Sequence[float] | None = None,
                    min_subsample_units: int = disc.MIN_SUBSAMPLE_UNITS,
                    analysis: Mapping[str, Any] | None = None) -> Outcome:
    """Discovery with `scheme` (seed `seed`; `schedule` [cap] for a fixed split) on fresh
    synthetic data, TopN(10, include_weak) applied, then the analysis (n_perm 199, alpha 0.05,
    or `analysis`) of the applied features."""
    drafts, draft_id = make_draft(home, data=synthetic(n_units, seed, delta=delta))
    try:
        root = drafts.path(draft_id)
        fixed = {} if schedule is None else {"schedule": tuple(schedule), "cap": schedule[-1]}
        request = disc.DiscoveryRequest(
            module=discovery_module.info.name, params={},
            scheme=disc.SchemeRequest(type=scheme, seed=seed, **fixed))
        info = disc.run_discovery(root, discovery_module, request,
                                  min_subsample_units=min_subsample_units)
        rows = [r for r in disc.run_detail(drafts, draft_id, info.run_id)["candidates"]
                if r["status"] != "DROPPED"][:TOP]
        status = {r["key"]: r["status"] for r in rows}
        labels: dict[str, str] = {}
        if rows:
            disc.apply_run(drafts, draft_id, info.run_id, disc.TopN(TOP, include_weak=True))
            catalog = {r["feature_name_preview"].upper(): r["key"] for r in rows}
            found = verdicts(evaluation_adapter(root, info.run_id, scheme == "insample"), root,
                             list(catalog), {"n_perm": N_PERM, "alpha": ALPHA, "seed": seed,
                                             **(analysis or {})})
            labels = {catalog[name]: label for name, label in found.items()}
        return Outcome(stop=info.stop, fraction=float(info.consumption["fraction"]),
                       status=status, labels=labels)
    finally:
        drafts.delete(draft_id)


def false_rate(outcomes: Sequence[Outcome]) -> Rate:
    """Every RECOVERABLE label is false under the null; the denominator is runs x TOP."""
    hits = [sum(label == "RECOVERABLE" for label in o.labels.values()) for o in outcomes]
    k, n = sum(hits), len(outcomes) * TOP
    lo = 0.0 if k == 0 else float(stats.beta.ppf(0.025, k, n - k + 1))
    hi = 1.0 if k == n else float(stats.beta.ppf(0.975, k + 1, n - k))
    return Rate(n_runs=len(outcomes), false=k, p_hat=k / n, ci=(lo, hi),
                fwer=float(np.mean([h > 0 for h in hits])))


# --- Null calibration (NC) ---------------------------------------------------------------------

class NullRuns:
    """The R_NULL outcomes of each (discovery module, scheme), computed once per session."""

    def __init__(self, home: str):
        self.home, self.done = home, {}

    def __call__(self, name: str, scheme: str) -> list[Outcome]:
        if (name, scheme) not in self.done:
            os.makedirs(os.path.join(self.home, f"{name}_{scheme}"), exist_ok=True)
            self.done[name, scheme] = [
                calibration_run(os.path.join(self.home, f"{name}_{scheme}"), module(name),
                                scheme, seed) for seed in range(R_NULL)]
        return self.done[name, scheme]


@pytest.fixture(scope="module")
def null(tmp_path_factory):
    return NullRuns(str(tmp_path_factory.mktemp("calibration_null")))


def adaptive_modules() -> list[str]:
    """NC-01's discovery modules: the registry's and the planted oracle."""
    return [*registry.modules(), ORACLE]


def by_stop(outcomes: Sequence[Outcome]) -> dict[str, Rate]:
    return {stop: false_rate([o for o in outcomes if o.stop == stop])
            for stop in ("SATURATED", "CAP") if any(o.stop == stop for o in outcomes)}


@pytest.mark.parametrize("name", adaptive_modules())
@pytest.mark.calibration
@pytest.mark.slow
def test_nc01_adaptive_is_calibrated(null, name):
    rate = false_rate(null(name, "adaptive"))
    print(f"NC-01 {name} adaptive: {rate}")
    assert rate.ci[0] <= ALPHA, rate


@pytest.mark.parametrize("name", adaptive_modules())
@pytest.mark.calibration
@pytest.mark.slow
def test_nc02_adaptive_is_calibrated_by_stop_reason(null, name):
    rates = by_stop(null(name, "adaptive"))
    print(f"NC-02 {name} adaptive: {rates}")
    assert all(rate.ci[0] <= ALPHA for rate in rates.values()), rates


@pytest.mark.calibration
@pytest.mark.slow
def test_nc03_insample_leak_is_detected(null):
    """The harness's positive control: in-sample selection by the oracle is not calibrated."""
    rate = false_rate(null(ORACLE, "insample"))
    print(f"NC-03 {ORACLE} insample: {rate}")
    assert rate.ci[0] > ALPHA, rate


@pytest.mark.calibration
@pytest.mark.slow
def test_nc04_blind_is_calibrated(null):
    rate = false_rate(null(RANDOM, "blind"))
    print(f"NC-04 {RANDOM} blind: {rate}")
    assert rate.ci[0] <= ALPHA, rate


def git_commit() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                              text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def certification_record(record: dict[str, Any], results: Mapping[tuple[str, str], list[Outcome]],
                         *, commit: str | None, date: str) -> dict[str, Any]:
    """`record` ({module: {version: {scheme: {passed, p_hat, ci, n_runs, commit, date}}}}) with
    the NC results of each (module, scheme) in `results` replaced; passed: calibrated (the CI
    lower bound at most alpha, for adaptive also within each stop reason)."""
    out = json.loads(json.dumps(record))
    for (name, scheme), outcomes in sorted(results.items()):
        rate = false_rate(outcomes)
        passed = rate.ci[0] <= ALPHA and (scheme != "adaptive" or all(
            r.ci[0] <= ALPHA for r in by_stop(outcomes).values()))
        version = module(name).info.version
        out.setdefault(name, {}).setdefault(version, {})[scheme] = {
            "passed": passed, "p_hat": rate.p_hat, "ci": list(rate.ci), "n_runs": rate.n_runs,
            "commit": commit, "date": date}
    return out


@pytest.mark.calibration
@pytest.mark.slow
def test_certification_record(null):
    """Writes certification.json from every NC result of the session (all of them if run
    alone)."""
    for name in adaptive_modules():
        null(name, "adaptive")
    null(ORACLE, "insample")
    null(RANDOM, "blind")
    record = certification_record(registry.certification(), null.done, commit=git_commit(),
                                  date=dt.date.today().isoformat())
    with open(registry.CERTIFICATION, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(record, fh, indent=2, sort_keys=True)
        fh.write("\n")
    assert registry.certification() == record


# --- Power control (PC) ------------------------------------------------------------------------

def power(home: str, delta: float, seeds: Sequence[int],
          schedule: Sequence[float] | None = None) -> tuple[float, float]:
    """(share of runs where the planted motif is STRONG and RECOVERABLE, mean consumed share)
    of the oracle with adaptive discovery."""
    found = [calibration_run(home, module(ORACLE), "adaptive", seed, delta=delta,
                             schedule=schedule) for seed in seeds]
    hits = [o.status.get(PLANTED) == "STRONG" and o.labels.get(PLANTED) == "RECOVERABLE"
            for o in found]
    return float(np.mean(hits)), float(np.mean([o.fraction for o in found]))


@pytest.mark.calibration
@pytest.mark.slow
def test_pc01_planted_motif_is_found(tmp_path):
    share, consumed = power(str(tmp_path), 0.5, range(10_000, 10_000 + R_POWER))
    print(f"PC-01 delta 0.5: power {share:.2f}, consumed fraction {consumed:.3f}")
    assert share * R_POWER >= 16


@pytest.mark.calibration
@pytest.mark.slow
def test_pc02_adaptive_against_a_fixed_split(tmp_path):
    """Reports power and consumed share of adaptive stopping and of a fixed split at the cap."""
    cap = disc.SchemeRequest(type="adaptive", seed=0).cap
    seeds = range(20_000, 20_000 + R_POWER)
    for delta in PC_DELTAS:
        adaptive = power(str(tmp_path), delta, seeds)
        fixed = power(str(tmp_path), delta, seeds, schedule=[cap])
        print(f"PC-02 delta {delta}: adaptive power {adaptive[0]:.2f} consumed "
              f"{adaptive[1]:.3f}; fixed power {fixed[0]:.2f} consumed {fixed[1]:.3f}")
        assert fixed[1] == cap and adaptive[1] <= cap


# --- The harness itself ------------------------------------------------------------------------

SMOKE = {"n_perm": 9, "n_boot": 20, "n_sim": 10}


@pytest.mark.slow
@pytest.mark.parametrize("name, scheme", [(ORACLE, "adaptive"), (ORACLE, "insample"),
                                          (RANDOM, "blind")])
def test_harness_smoke(tmp_path, name, scheme):
    """The calibration path on small data: every applied candidate is judged."""
    out = calibration_run(str(tmp_path), module(name), scheme, 3, delta=1.0, n_units=1500,
                          min_subsample_units=50, analysis=SMOKE)
    assert len(out.status) == TOP and set(out.labels) == set(out.status)
    assert set(out.labels.values()) <= {"RECOVERABLE", "UNDERPOWERED",
                                        "ABSENT_AT_ADEQUATE_POWER", "NON_IDENTIFIABLE",
                                        "NOT_EVALUATED"}
    assert out.fraction == (0.5 if scheme == "adaptive" else 1.0) or out.stop == "SATURATED"


def test_certification_record_merges():
    outcomes = [Outcome("CAP", 0.5, {}, {"a": "RECOVERABLE"})] + [
        Outcome("CAP", 0.5, {}, {"a": "UNDERPOWERED"})] * 9
    record = {"other": {"1.0.0": {"adaptive": {"passed": True}}},
              ORACLE: {"0.0.1": {"blind": {"passed": False}}}}
    out = certification_record(record, {(ORACLE, "insample"): outcomes}, commit="c",
                               date="2026-01-01")
    entry = out[ORACLE][module(ORACLE).info.version]["insample"]
    assert (entry["n_runs"], entry["p_hat"], entry["commit"]) == (10, 1 / 100, "c")
    assert entry["passed"] is True and 0.0 < entry["ci"][0] <= ALPHA
    assert out["other"] == record["other"] and out[ORACLE]["0.0.1"] == record[ORACLE]["0.0.1"]
    rate = false_rate([Outcome("CAP", 0.5, {}, {"a": "RECOVERABLE", "b": "RECOVERABLE"})] * 5)
    assert (rate.false, rate.p_hat, rate.fwer) == (10, 0.2, 1.0)
    assert rate.ci[0] == pytest.approx(stats.beta.ppf(0.025, 10, 41))
