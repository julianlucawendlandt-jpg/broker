# Experiment planning v1: spec change log

This log records every change made to the two planning specs while the code and tests were
built:

- *Experiment planning v1: test specification* (Nov 20, 2026), "the test spec";
- *Experiment planning v1: development specification* (Nov 20, 2026), "the development spec".

The development spec says that where the two disagree the tests win, and this log records the
correction. It is kept by hand, not in git.

Each entry gives:

- the spec and section;
- the original text, quoted exactly ("Was");
- the replacement text ("Now");
- why it changed;
- the tests and code it affects.

Entries are in three groups:

- **A. Corrections.** A claim of a spec does not hold, and the text changes.
- **B. Additions.** A spec was silent or ambiguous, or following it literally would break
  something, and a rule is added.
- **C. Test-suite changes.** The tests changed but the specs did not.

The last section lists what is still open, including the open points P-1 to P-7.

---

## A. Corrections

### PS-01: PR-06, the starved scenario has 16 bins

- **Spec:** test spec, PR-06.
- **Was:** "a starved scenario: n\_units = 10, one flagged unit, 20 reads in all; the test first
  asserts that precondition".
- **Now:** "a starved scenario: n\_units = 10, n\_bins = 16, one flagged unit, 20 reads in all;
  the test first asserts that precondition".
- **Why:** with the default 4 bins the scenario is not starved. The power at MDE\_MAX is 0.94,
  above the 0.8 target, so `mde` is a number and the None branch is never reached. At 16 bins
  the power at MDE\_MAX is 0.53, below the target.
- **Tests:** `test_prospective.py::test_pr06_mde_none_when_starved`.

### PS-02: PR-08, uneven depth at beta = inf

- **Spec:** test spec, PR-08.
- **Was:** "at beta = inf it changes by less than 1% (the formula charges uneven depth only
  through overdispersion)".
- **Now:** "at beta = inf, F = 1 at every depth\_spread, and MDE · sqrt(rho (1 − rho)) does not
  change (1e-6 relative), where rho is the flagged units' share of the reads (the formula
  charges uneven depth only through overdispersion; at beta = inf what changes is which share
  of the reads the flagged units hold)."
- **Why:** the parenthesis is right and the 1% figure is not. At beta = inf, F = 1 for any
  depths, so overdispersion charges nothing. But the seeded flag assignment puts the flagged
  units on particular depths, so their share of the reads, rho, moves with depth\_spread. For a
  scenario template the information is exactly N · rho (1 − rho) · M, so the MDE scales with
  1 / sqrt(rho (1 − rho)). The MDE changes by 5.9% between depth\_spread 0 and 2, entirely
  through rho; the product is constant to about 1e-11. The test pins the mechanism instead of a
  tolerance that another seed could break. CA-06 measures the same question by simulation.
- **Tests:** `test_prospective.py::test_pr08_uneven_depth_raises_the_mde_only_with_overdispersion`.

---

## B. Additions

### PS-03: `InvalidPlan` survives pickling

- **Spec:** development spec 2, "Exception and helpers".
- **Now:** `InvalidPlan` as specified, plus `__reduce__`, so a pickled `InvalidPlan` comes back
  with the same `violations`.
- **Why:** an exception whose `__init__` takes the violation list does not unpickle by default
  (Python passes the message string back as the list). Errors cross process boundaries in this
  project (`run_isolated`, the calibration's process pool).
- **Tests:** `test_scenario.py::test_invalid_plan_survives_pickling`.

### PS-04: validation messages and types

- **Spec:** development spec 2, the `Scenario` and `PlanSpec` tables.
- **Now:** every violation reads "`<field>: must be <rule>, got <value>`", the field being the
  message prefix of the table (`size: n_units x n_bins = 1666667 x 3 = 5000001 rows, …`;
  `design_space.replicates: must be integers >= 2, got …`). An int is a Python or NumPy
  integer and never a bool; a number is an int or a float. The key lists of `design_space`
  and `prices` are private constants of `core.types`.
- **Why:** the spec gives the prefixes but no message form; one form for both records lets
  `data.plans` prefix each violation with its table.
- **Tests:** `test_scenario.py::test_sc01_*`, `test_sc02_*`, `test_sc03_size_limit`.

### PS-05: `e^effect` cannot overflow

- **Spec:** development spec 2 (`effect`: "number, finite, > 0") and 7.1 (`effect_fold` =
  e^effect).
- **Now:** `effect_fold` (in the assumptions and in `plan_summary`) is inf where e^effect
  overflows, that is above about 709.
- **Why:** `effect` has no upper bound, and `math.exp` raises `OverflowError` beyond it.
- **Tests:** `test_prospective.py::test_effect_fold_of_a_huge_effect_is_infinite`.

### PS-06: the variants search when the largest factor misses the target

- **Spec:** development spec 4.5.
- **Was:** "Otherwise take the last grid point below target and the next one, and bisect
  between them".
- **Now:** as before; if the last grid point below the target is the largest one (power
  reaches the target in between and falls back below it), the answer is None, as when no grid
  point reaches it.
- **Why:** there is no next grid point to bisect towards, and a factor whose power falls below
  the target at larger factors is not an answer to "how many variants are needed".
- **Tests:** `test_prospective.py::test_pr11_*`.

### PS-07: the run-table route and the plan tables in `HEADERS`

- **Spec:** development spec 7.1, "`HEADERS.update(PLAN_SCHEMAS)`".
- **Now:** as specified, and the service's run-table lookup (`GET
  /runs/{run_id}/tables/{name}` and its `.tsv` form) treats only the run tables as names:
  `HEADERS` without `PLAN_SCHEMAS`. This edits one existing line of `service/app.py`.
- **Why:** the route checked a name against `HEADERS` and then read it from the run. With the
  plan tables in `HEADERS`, `/runs/{id}/tables/plan_summary` passed the check and failed with
  a 500 instead of the 404 every other unknown name gets.
- **Tests:** `test_service_runs.py` (a plan table name answers 404 NOT\_FOUND);
  `test_data_specs_export.py::test_dp10_analysis_schemas_unchanged` (the existing entries of
  `HEADERS` are unchanged, and the only new ones are the plan tables).

### PS-08: when `data.plans.resolve` constructs a dataclass

- **Spec:** development spec 6, `resolve` step 5.
- **Was:** "If the fields of a dataclass passed steps 1 to 4, construct it inside `try`."
- **Now:** a dataclass is constructed only if none of its tables (`scenario`; `question`,
  `design_space`, `prices`) has a problem from steps 1 to 4, unknown keys included, and if no
  unknown preset was named (the preset would have filled required values).
- **Why:** the spec's "the fields … passed" leaves unknown keys and unknown presets open. A
  value missing because of either would otherwise reach the dataclass as a `TypeError`.
- **Also:** `load` turns a file it cannot read into `ManifestError` too, as it does invalid
  TOML. `TABLES` (each table's keys and defaults) is a public constant, which the service's
  request model is tested against.
- **Tests:** `test_plans.py::test_dp03_*`, `test_dp04_plan_file`;
  `test_service_contract.py::test_sv06_plan_body_is_the_plan_file`.

### PS-09: `data.plan` reads the core version

- **Spec:** development spec 7.2, `plan.json` ("data\_version", "core\_version") and test spec
  DP-09.
- **Now:** `data.plan` imports `core` (for `core.__version__`) besides `core.prospective`, as
  `data.export` already does; the boundary test allows it. `plan_record(req, result)` builds
  the content of `plan.json`. On invalid input the command prints `error: invalid plan` and
  one problem per indented line, or `error: <message>` for a problem without a list (a
  non-empty folder).
- **Tests:** `test_data_boundary.py`, `test_plan_cli.py`.

### PS-10: service details

- **Spec:** development spec 8.
- **Now:**
  - the router is `_planning_router()` without the `config` argument, which it does not use;
  - `PlanHeader.id` is required, as are the `plan`, `scenario` and `question` tables, so
    leaving one out is REQUEST\_INVALID (the spec's model table marks only `preset`,
    `design_space` and `prices` optional); every other field is optional, as specified;
  - JSON integers given as integral floats (`4.0`) are converted by pydantic before
    `resolve` sees them, as everywhere in the API, so the service accepts what a plan file
    refuses (`n_bins = 4.0`).
- **Tests:** `test_plans_api.py::test_sv03_*`.

### PS-11: calibration details

- **Spec:** development spec 5 and test spec 6.
- **Now:**
  - the cells use reads\_per\_library = 5e5 and prevalence = 0.1, which neither spec fixes;
    CA-01's three scenarios use them too, with n\_units = 2,000;
  - a `power.estimate` of check X in cell c uses the seed `rng.derive_seed(SEED, X, c)`;
    `seed_root` is written as "20261120/X/c";
  - CA-05 simulates `Design(R, m=1.0)` from the cell's two-replicate template; CA-06 uses the
    effect whose forecast is 0.6 at depth\_spread 0 for both spreads;
  - CA-02 and CA-03 come from one `power.estimate` per cell; a last row gives CA-03's mean
    signed error;
  - the command exits 1 when a gate row fails, 0 otherwise.
- **Tests:** `test_planning_calibration.py`.

---

## C. Test-suite changes

### PS-12: test file locations

- **Specs:** test spec 4 to 9; development spec 5.
- **Was:** "`tests/core/test_scenario.py`", "`tests/core/test_prospective.py`",
  "`tests/data/test_plans.py`", "`tests/data/test_plan_cli.py`",
  "`tests/service/test_plans_api.py`", "`tests/test_planning_regression.py`",
  "`tests/calibration/test_planning_calibration.py`".
- **Now:** the project keeps every test flat in `test/`: `test_scenario.py`,
  `test_prospective.py`, `test_planning_calibration.py`, `test_plans.py`,
  `test_plan_cli.py`, `test_plans_api.py`, `test_planning_regression.py`. The snapshots of
  RG-02 to RG-06, DP-10 and SV-06 are in `test/snapshots/planning/`, written by
  `test/planning_snapshots.py` before any planning code existed.

### PS-13: slow and perf markers, and the speed limit

- **Specs:** test spec 4, 5, 6, 8.
- **Now:** SC-14, the n\_sim > 0 part of PR-15 and the calibration gate are marked `slow`;
  PR-17 and SV-08 are marked `perf` and `slow`. The default test run excludes `slow`; run them
  with `pytest -m slow <file>`. A fast smoke test runs one task of every calibration check at
  toy sizes. PR-17's 2 s assertion on `run` is commented out (Nov 20, 2026, at the user's
  request; see Open); its 50 ms limit on the answers stays.

### PS-14: edited existing test files

- **Spec:** test spec RG-01.
- **Was:** "The only edited test files are the three additions named in DP-09, DP-10 and
  SV-06."
- **Now:** those three (`test_data_boundary.py`, `test_data_specs_export.py`,
  `test_service_contract.py`), plus:
  - `test/data_inputs.py`, which gains the plan file `PLAN_FILE` shared by DP-04 and DP-08;
  - `test_service_runs.py`, one assertion for PS-07.

  In `test_service_contract.py` the endpoint tables of CT-02 gain the two routes, since CT-02
  lists every endpoint. A guard next to SV-06 checks that the request body's tables and keys
  equal `data.plans.TABLES`.
- **Why:** additive changes the new code needs; no existing assertion changes.

---

## Open

- **Speed (PR-17, SV-08) on this machine** (Intel i7-8650U laptop): a plan of 50,000 units
  takes about 10 s through the service (SV-08: 10.2 s, limit 2.5 s). The answers themselves
  (design grid, MDE, variants) take 51 ms, just over PR-17's 50 ms, mostly scipy overhead in
  `forecast.power_from` (about 0.4 ms a call, about 100 calls). The rest is code the specs
  keep unchanged:
  - `forecast.design_depths`, which the development spec prescribes for t, walks the units
    one at a time;
  - validating the 50,000-unit `ReplicatedCounts`;
  - its `content_hash`, which the provenance needs.

  PR-17's 2 s assertion is suspended (PS-13); SV-08 keeps its limit. Whether this laptop is
  the reference machine is for the spec's owner.
- **Memory over 300 plans of 50,000 units** (development spec 9): not yet measured. Run from
  `src/` a loop of 300 `prospective.run` calls on 50,000-unit scenarios and record the
  resident memory every 25 plans. If it keeps growing, the layout cache of `core.models`,
  which has no release, is the suspect.
- **The calibration gate (CA-01 to CA-03) has not been run.** It takes hours:
  `python -m analysis.planning.calibrate --suite gate` (from `src/`), or
  `pytest -m slow test/test_planning_calibration.py`. Results go to
  `results/planning/calibration.tsv` and `calibration.json`.
- **Open points of the test spec**, carried forward:
  - P-1 (values of the placeholder preset): open; beta = 50 and depth\_spread = 1.0 are used,
    labelled as a placeholder in every output (preset source, assumption sources).
  - P-2 (calibration tolerance and gate): tau = 0.10; decide after the first CA run.
  - P-3 (replicate count): the forecast ignores R; every result says so
    (`replicates_affect_power`); CA-05 reports the simulated effect.
  - P-4 (degrees of freedom): d = n\_bins, as the forecast and the analysis count it.
  - P-5 (uneven depth): see PS-02; CA-06 reports it.
  - P-6 (effect unit): the effect is the top/bottom log-ratio (D-3), with e^effect shown as
    `effect_fold`; translation from "x% more expression" is v2.
  - P-7 (simulation in the service): `n_sim > 0` is refused with PLAN\_INVALID; v2.
