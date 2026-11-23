"""Calibration of experiment planning v1 (CA-01 to CA-06): the forecast of `core.prospective`
against the full simulation path, on scenario templates.

    python -m analysis.planning.calibrate --suite gate|report|all [--workers N]
                                          [--out results/planning/]

The gate (CA-01 to CA-03) decides the release of `core.prospective`; the report suite (CA-04 to
CA-06) only records. Writes `calibration.tsv`, one row per (check, cell, R), and
`calibration.json` (core version, git commit, tau, command line). Calls the core directly,
never the data module or the service.

Seeds: dataset j of check X in cell c uses rng.derive_seed(SEED, X, c, j), and a
power.estimate of check X in cell c uses rng.derive_seed(SEED, X, c); every row names its
`seed_root` "SEED/X/c", so any cell can be rerun alone. One task per (check, cell) on a spawn
pool; each task builds its own template, so tasks share nothing.
"""
from __future__ import annotations

import argparse
import json
import math
import multiprocessing as mp
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

import core
from analysis.recoverability import config
from core import binning, forecast, models, planner, power, prospective, rng, scenario, simulate
from core.types import AnalysisSpec, Design, Scenario

SEED = 20261120
ALPHA = 0.05
TAU = 0.10                        # open point P-2
TARGETS = (0.3, 0.6, 0.85)        # forecast power of the three effects per cell
N_SIM = 200                       # simulated datasets per power.estimate
N_DATASETS = 100                  # datasets per CA-01 scenario and per CA-04 cell
COLUMNS = ("check", "cell", "beta", "depth_spread", "n_bins", "R", "effect", "forecast_power",
           "sim_power", "sim_lo", "sim_hi", "diff", "n", "seed_root", "gate", "passed")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))
DEFAULT_OUT = os.path.join(ROOT, "results", "planning")


def cell_scenario(beta: float, depth_spread: float, **changes: Any) -> Scenario:
    """A cell of test spec section 6: 5,000 units, 4 bins, 5 folds, R = 2."""
    fields = {"n_units": 5000, "n_bins": 4, "n_replicates": 2, "reads_per_library": 5e5,
              "depth_spread": depth_spread, "beta": beta, "prevalence": 0.1, "n_folds": 5}
    return Scenario(**{**fields, **changes})


# The three CA-01 scenarios: (n_bins, beta, depth_spread), 2,000 units.
CA01 = ((2, 20.0, 0.0), (4, 50.0, 1.0), (8, math.inf, 1.0))
PAIRS = tuple((beta, spread) for beta in (20.0, math.inf) for spread in (0.0, 1.0))


@dataclass(frozen=True)
class Engine:
    """A scenario's template, baseline and signal per read, built once per task."""
    s: Scenario
    template: Any
    base: Any
    t: np.ndarray
    s_unit: float
    d: int
    K: int

    @classmethod
    def of(cls, s: Scenario) -> Engine:
        template = scenario.build(s)
        base = scenario.baseline_fit(template, scenario.bin_shares(s))
        depths = forecast.design_depths(template, Design(R=s.n_replicates, m=1.0))
        s_unit = prospective.signal_per_read(
            template, base, (scenario.HYPOTHESIS,),
            {scenario.HYPOTHESIS: scenario.trend(s.n_bins, 1.0)}, depths)
        return cls(s, template, base, np.array([depths[u.id] for u in template.units]), s_unit,
                   template.feature(scenario.HYPOTHESIS).n_columns,
                   len({u.group for u in template.units}))

    def effect_for(self, target: float) -> float:
        """The effect whose forecast power at the reference design is `target`."""
        effect = prospective.minimum_detectable_effect(self.s_unit, self.t, self.s.beta, self.d,
                                                       self.K, ALPHA, target)
        if effect is None:
            raise ValueError(f"no effect up to MDE_MAX reaches power {target}")
        return effect

    def forecast_power(self, effect: float) -> float:
        return prospective.power_of(effect ** 2 * self.s_unit, self.t, self.s.beta, self.d,
                                    self.K, ALPHA)

    def simulated(self, effect: float, R: int, seed: int) -> Any:
        """power.estimate with the arguments of PR-15 at Design(R, m=1.0)."""
        return power.estimate(
            template=self.template, base=self.base, h=scenario.HYPOTHESIS, delta=effect,
            beta=self.s.beta, design=Design(R=R, m=1.0),
            baseline=models.GLM((scenario.COVARIATE,), [], 1.0),
            candidate=models.GLM((scenario.COVARIATE,), [scenario.HYPOTHESIS], 1.0),
            n_folds=None, bin_map=binning.bin_map(self.template.units, 1), min_total=1,
            n_sim=N_SIM, alpha=ALPHA, seed=seed,
            plants=[(scenario.HYPOTHESIS, scenario.trend(self.s.n_bins, effect))])

    def analyse(self, effect: float, seed: int) -> Any:
        """planner.run on one dataset simulated with the trend plant at `effect` (0: none):
        T5 with 19 permutations, no bootstrap, bin width 1, full depth."""
        plants = [(scenario.HYPOTHESIS, scenario.trend(self.s.n_bins, effect))] if effect else []
        data = simulate.simulate(self.template, self.base, plants, self.s.beta,
                                 Design(R=2, m=1.0), seed)
        return planner.run(data, AnalysisSpec(
            hypotheses=(scenario.HYPOTHESIS,), baseline_covariates=(scenario.COVARIATE,),
            n_perm=19, n_boot=0, bin_widths=(1,), depth_fractions=(1.0,), seed=seed))


def _name(beta: float, spread: float, target: float | None = None) -> str:
    out = f"beta{beta:g}-spread{spread:g}"
    return out if target is None else f"{out}-p{target:g}"


def _row(check: str, cell: str, e: Engine, **values: Any) -> dict[str, Any]:
    return {"check": check, "cell": cell, "beta": e.s.beta, "depth_spread": e.s.depth_spread,
            "n_bins": e.s.n_bins, "R": e.s.n_replicates, "seed_root": f"{SEED}/{check}/{cell}",
            **values}


def _sim_row(check: str, cell: str, e: Engine, effect: float, R: int, **extra: Any) -> dict:
    sim = e.simulated(effect, R, rng.derive_seed(SEED, check, cell))
    forecast_power = e.forecast_power(effect)
    return _row(check, cell, e, R=R, effect=effect, forecast_power=forecast_power,
                sim_power=sim.power, sim_lo=sim.ci[0], sim_hi=sim.ci[1],
                diff=forecast_power - sim.power, n=sim.n_sim, **extra)


# --- Tasks: one per (check, cell), each returning its rows -------------------------------------

def ca01(n_bins: int, beta: float, spread: float) -> list[dict]:
    """The share of null datasets with T5 p <= alpha; passes when its Wilson interval holds
    alpha (with 19 permutations p moves in steps of 1/20, so it is exactly alpha when
    calibrated)."""
    cell = f"bins{n_bins}-{_name(beta, spread)}"
    e = Engine.of(cell_scenario(beta, spread, n_units=2000, n_bins=n_bins))
    k = sum(e.analyse(0.0, rng.derive_seed(SEED, "CA-01", cell, j)).value(
        "T5", scenario.HYPOTHESIS).p <= ALPHA for j in range(N_DATASETS))
    lo, hi = power.wilson(k, N_DATASETS)
    return [_row("CA-01", cell, e, sim_power=k / N_DATASETS, sim_lo=lo, sim_hi=hi,
                 diff=k / N_DATASETS - ALPHA, n=N_DATASETS, gate=True,
                 passed=lo <= ALPHA <= hi)]


def ca02(beta: float, spread: float, target: float) -> list[dict]:
    """CA-02 (|forecast - simulated| <= tau) and CA-03 (forecast - simulated <= tau) of one
    cell, from one power.estimate."""
    cell = _name(beta, spread, target)
    e = Engine.of(cell_scenario(beta, spread))
    row = _sim_row("CA-02", cell, e, e.effect_for(target), e.s.n_replicates, gate=True)
    return [{**row, "passed": abs(row["diff"]) <= TAU},
            {**row, "check": "CA-03", "passed": row["diff"] <= TAU}]


def ca04(beta: float, spread: float, target: float) -> list[dict]:
    """Report: the share of datasets labelled RECOVERABLE, next to the forecast."""
    cell = _name(beta, spread, target)
    e = Engine.of(cell_scenario(beta, spread))
    effect = e.effect_for(target)
    k = sum(e.analyse(effect, rng.derive_seed(SEED, "CA-04", cell, j)).value(
        "T10", scenario.HYPOTHESIS).label == "RECOVERABLE" for j in range(N_DATASETS))
    lo, hi = power.wilson(k, N_DATASETS)
    forecast_power = e.forecast_power(effect)
    return [_row("CA-04", cell, e, effect=effect, forecast_power=forecast_power,
                 sim_power=k / N_DATASETS, sim_lo=lo, sim_hi=hi,
                 diff=forecast_power - k / N_DATASETS, n=N_DATASETS)]


def ca05(beta: float) -> list[dict]:
    """Report (P-3): simulated power at R = 2, 3, 4; the forecast ignores R."""
    cell = _name(beta, 1.0, 0.6)
    e = Engine.of(cell_scenario(beta, 1.0))
    effect = e.effect_for(0.6)
    return [_sim_row("CA-05", cell, e, effect, R) for R in (2, 3, 4)]


def ca06(spread: float) -> list[dict]:
    """Report (P-5): beta = inf, the effect with forecast 0.6 at even depth, at depth_spread
    0 and 2."""
    effect = Engine.of(cell_scenario(math.inf, 0.0)).effect_for(0.6)
    cell = _name(math.inf, spread, 0.6)
    e = Engine.of(cell_scenario(math.inf, spread))
    return [_sim_row("CA-06", cell, e, effect, e.s.n_replicates)]


SUITES: dict[str, list[tuple[Callable[..., list[dict]], tuple]]] = {
    "gate": [(ca01, args) for args in CA01]
            + [(ca02, (beta, spread, target)) for beta, spread in PAIRS for target in TARGETS],
    "report": [(ca04, (beta, spread, target)) for beta, spread in PAIRS for target in TARGETS]
              + [(ca05, (beta,)) for beta in (20.0, math.inf)]
              + [(ca06, (spread,)) for spread in (0.0, 2.0)],
}
SUITES["all"] = SUITES["gate"] + SUITES["report"]


def _call(task: tuple[Callable[..., list[dict]], tuple]) -> list[dict]:
    fn, args = task
    return fn(*args)


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    return repr(float(value)) if isinstance(value, float) else str(value)


def write(rows: Sequence[dict], out_dir: str, argv: Sequence[str]) -> tuple[str, str]:
    """calibration.tsv (COLUMNS, one row per (check, cell, R)) and calibration.json."""
    os.makedirs(out_dir, exist_ok=True)
    tsv, manifest = (os.path.join(out_dir, f"calibration.{ext}") for ext in ("tsv", "json"))
    with open(tsv, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\t".join(COLUMNS) + "\n")
        fh.writelines("\t".join(_cell(r.get(c)) for c in COLUMNS) + "\n" for r in rows)
    with open(manifest, "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"core_version": core.__version__, "git_commit": config.git_commit(),
                   "tau": TAU, "alpha": ALPHA, "n_sim": N_SIM, "n_datasets": N_DATASETS,
                   "seed": SEED, "command": ["python", "-m", "analysis.planning.calibrate",
                                             *argv]}, fh, indent=2, sort_keys=True)
        fh.write("\n")
    return tsv, manifest


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(prog="python -m analysis.planning.calibrate")
    ap.add_argument("--suite", required=True, choices=tuple(SUITES))
    ap.add_argument("--workers", type=int, default=None,
                    help="processes (default: analysis.recoverability.config.default_workers)")
    ap.add_argument("--out", default=DEFAULT_OUT)
    args = ap.parse_args(argv)
    tasks = SUITES[args.suite]
    workers = min(args.workers or config.default_workers(), len(tasks))
    with mp.get_context("spawn").Pool(workers) as pool:
        rows = [row for rows in pool.imap(_call, tasks) for row in rows]
    gate = [r for r in rows if r.get("gate")]
    if any(r["check"] == "CA-03" for r in rows):
        errors = [r["diff"] for r in rows if r["check"] == "CA-03"]
        rows.append({"check": "CA-03", "cell": "mean signed error",
                     "diff": float(np.mean(errors)), "n": len(errors)})
    for path in write(rows, args.out, argv):
        print(path)
    failed = [f"{r['check']} {r['cell']}" for r in gate if not r["passed"]]
    print(f"gate: {len(gate) - len(failed)} of {len(gate)} passed"
          + (f"; failed: {', '.join(failed)}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
