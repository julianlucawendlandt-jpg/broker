"""Recoverability core: market-agnostic engine that decides whether a hypothesised positional
effect is recoverable from replicated count data (see docs/SPEC_CHANGES.md for the spec and its
change log).

Modules are layered; each imports only from layers below it:

    0 types
    1 rng, numerics, binning, thinning, folds
    2 models (package: models.models, models.utils), dispersion, simulate
    3 transfer, nulls, scenario
    4 power, forecast, resolution, identifiability
    5 verdict, design
    6 planner, prospective

Two entry points, neither importing the other: `planner` (analyse: is an effect recoverable
from this dataset?) and `prospective` (plan: which experiment detects this effect?
Experiment planning v1, docs/PLANNING_SPEC_CHANGES.md).
"""
__version__ = "0.1.0"
