"""Evaluation core: success-rate analysis of repeated agent or workflow runs over a fixed case
set (docs/EVAL_CORE.md).

The recoverability core (`core`) conditions on each unit's total and asks *where* counts fall;
agent evaluation asks *how often* a case run succeeds, in which slice, and whether a new version
changed it. This package answers those questions with a binomial likelihood and keeps the
recoverability core's method: held-out gain on cases the fit never saw, permutation nulls, power
by planting an effect into the real data's template, and the same verdict labels.

Cases are the units that carry the independence (folds, bootstraps and permutations move whole
cases); repeat runs only measure run-to-run flakiness. Run features (something that happened in
one case run, such as a step pattern) are tested with the run as the unit, still keeping a
case's runs together, and against a null that shuffles them within each case.

Modules are layered; each imports only from layers below it (and from `core.types` /
`core.rng` / `core.numerics`):

    0 types
    1 stats
    2 rates, slices, runfeatures, compare
    3 verdict
    4 run (the only entry point: `analyse`)

This package never imports `data` or `service`.
"""
__version__ = "0.2.0"
