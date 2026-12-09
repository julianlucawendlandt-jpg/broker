# Gate study: calibrated verdicts as decision gates in ML model selection

The study specified in [SPEC.md](SPEC.md). It tests whether gating ML selection decisions on the
framework's three-label verdict, with seeds added only where the verdict says UNDERPOWERED, makes
fewer wrong decisions than current practice at the same compute.

The study is a separate package, `gatestudy`. Nothing under the repository's `src/` is changed.
Only [framework.py](src/gatestudy/framework.py) imports the framework, and only public names from
`core` and `evalcore` (isolation rule 2, checked by G-1).

## Setup

The study has its own environment in `.venv/` (ignored). numpy and scipy are pinned to the
framework's versions.

```powershell
cd studies\gate_study
uv venv .venv --python 3.13
uv pip install --python .venv\Scripts\python.exe -e ".[test]"
$env:PYTHONPATH = "..\..\src;src"           # the framework (core, evalcore) and the study
```

Only the PYTHONPATH setup has been tried (open point O-1). The repository's pyproject declares
`core` and `evalcore` as packages, so an editable install of the framework should also work, but
that has not been tested.

## Running

```powershell
$py = ".venv\Scripts\python.exe"
& $py -m gatestudy.run --config configs/smoke.yaml check              # G-1..G-4, G-6..G-8
& $py -m gatestudy.run --config configs/smoke.yaml check --gate G-2 --write-golden
& $py -m gatestudy.run --config configs/smoke.yaml train --workers 4
& $py -m gatestudy.run --config configs/smoke.yaml decide
& $py -m gatestudy.run --config configs/smoke.yaml analyse
& $py -m pytest tests                    # fast tests; `-m slow` runs G-2 (minutes)
```

The stages run in order: smoke, gates, pilot, lock, main (SPEC 8.1).

- **T3/T4 download run (before the pilot):** a copy of `smoke.yaml` with T3 and T4 at smoke sizes
  and `download: true`, run with its own `--cache-dir` and `--results-dir` so the golden files
  stay as they are. `train` fetches each real dataset once in the main process before starting
  workers (parallel downloads race on the files). Done on Dec 8, 2026 into
  `~/scikit_learn_data`; the configs keep `download: false`.
- **Smoke needs T4 locally.** `smoke.yaml` lists T1, T2 and T4, and every listed task is
  required: without California housing in `data_home`, `train` stops with an error naming the
  path. An `optional:` task key is refused. (The first version skipped T4 when it was not
  cached, which made the golden files depend on the machine.)
- **Memory per worker (T3).** Measured on Dec 8, 2026 for one pilot T3 unit (260,000 rows × 63
  columns, float64): scikit-learn's covtype loader holds the full 581,012 × 54 float64 matrix
  (≈ 240 MB) while the unit is built; injection then keeps only the unit's rows (≈ 125 MB), and
  the full matrix is freed. Peak working set: 552 MB after the build, 573 MB after an M1 or M2
  oracle fit, **811 MB after an M3 fit** (scaling and scoring the 200,000 audit rows); peak commit
  1.2 GB. Data are kept float64: casting to float32 would not lower the loader's peak and would
  change every data digest. Peak commit per worker at pilot sizes, by unit (one pool task is one
  (task, replicate, family)):

  | | M1 | M2 | M3 |
  |---|---|---|---|
  | T1, T2 (200,000 audit rows) | 0.71 GB | 0.71 GB | 1.00 GB |
  | T3 | 0.98 GB | 0.98 GB | 1.23 GB |
  | T4 | 0.61 GB | 0.61 GB | 0.63 GB |

  M3 is the heavy family on every task with a 200,000-row audit set, not only on T3. The pool
  runs every task at once, so size `--workers` for the whole run:
  `workers ≤ min(cores, floor((free commit GB − 4) / 1.2))`, reading free commit as
  `FreeVirtualMemory` of `Win32_OperatingSystem`. A Windows allocation fails once the commit
  limit is reached (a MemoryError mid-fit); with too little RAM but enough page file, fits page
  instead, so on a machine with little RAM keep `workers × 0.8 GB` below physical memory as well.
  Results do not depend on `--workers` (G-2). `--cell T3/M3` (one cell per call) can run the
  heaviest cell with fewer workers; cells are independent, δ\* included.

- **Pilot:** `train` on PILOT refuses to start until G-1–G-4 and G-6–G-8 have passed on the smoke
  stage (`results/smoke/checks.tsv`). `analyse` on PILOT writes `pilot_summary.json`: δ\*, the
  κ convergence check and the next κ, the σ̂ quantiles, mean fit times, and the V5, study-power
  and compute projections. Pass `--main-config configs/main.yaml` to project to the main stage's
  sizes.
- **Lock:** copy the pilot's values into `configs/main.yaml`: δ\*, κ, R, `sklearn_version` and
  `cpu_hours_max`. Then `lock` writes `PREREGISTRATION.md`.
- **Main:** `decide` and `analyse` on MAIN refuse to run if the config, any file of
  `src/gatestudy`, the framework commit or the package versions changed since the lock.
  `--unlocked` runs anyway and writes to `results/main-EXPLORATORY/`.

PILOT and MAIN refuse to run unless the framework's `src/` is clean in git (isolation rule 7).

## Outputs (`results/<stage>/`)

Every table in SPEC 12.3 (revision 2 lists `gains.tsv`, `cells.tsv` and `sensitivity.tsv`
there too). Beyond those:

| File | Why |
| --- | --- |
| `exploratory/oc.tsv`, `exploratory/frontier.tsv` | the data behind the figures in SPEC 5.9. Plotting is not implemented |
| `checks.tsv` | gate results; the pilot reads the smoke stage's copy |
| `pilot_summary.json` | SPEC 8.1 step 3 (PILOT only) |

`gains.tsv` holds, per D1 pair, the 20 per-seed gains, μ and its SEs; the analyses that re-run
the D1 arms read it (P_FLIP sensitivity, X4, X7, frontier).

## Interpretations and deviations

Points the spec left open or where the first implementation did not follow it literally. SPEC
revision 2 (Dec 8, 2026) writes all of them into the spec; the section is given in brackets.

1. **Python ≥ 3.12, not 3.11.** The framework's own pyproject requires 3.12 [6.2].
2. **The cache key adds a data digest** and a format number [7.4].
3. **Cache granularity.** Decision, A/A and oracle entries are per (configuration, seed); one
   ORACLE_SUM entry per configuration holds the float32 seed-sum of per-example audit losses. It
   is written after all the configuration's oracle seeds, so a resume refits them all [7.4].
4. **A failed decision fit fails the decision for every arm,** even arms that read fewer seeds.
   The decision keeps the incumbent but leaves the E1 numerator and denominator
   (`outcome_row` sets error to NaN; `errors_by_block` skips it; tested) [5.6, 4.6].
5. **NON_IDENTIFIABLE keeps the incumbent** [5.2, 7.7].
6. **D1 does not apply rule 0** [4.4, 5.2].
7. **D2 final configurations are trained in `train`** (a second phase), so `decide` and
   `analyse` never train [7.8, 8.5].
8. **Linking on null directions uses the projector onto the null space** [7.6].
9. **One-hot reference coding drops zero-variance levels first** [7.6].
10. **The partial correlation for links** is `|Q_ij| / sqrt(Q_ii Q_jj)`, Q = pinv(R) [7.6].
11. **V1 and V2 are judged pooled over the 8 seeded cells,** by a block-bootstrap interval;
    per-cell rows are reported [3].
12. **V3 compares** the mean forecast power at the true effect kδ\* with the observed rate of
    RECOVERABLE, by the point estimate [3].
13. **V4 has no exact-linear-combination row;** G-6 covers that case [3].
14. **G-3 checks VERDICT_SEQ at δ\*/σ ∈ {0.25, 0.5, 1}** [9.1].
15. **G-2 masks the `seconds` column of `fits.tsv`** [9.1].
16. **κ is iterated in the pilot.** `pilot_summary.json` reports, per synthetic task, the median
    z08 effect over δ\* and whether it is within ±25 %. If it is, lock the pilot's κ. If not,
    rerun the pilot at the interpolated κ, at most 3 rounds [8.1]. The interpolation uses the
    median effects of z07–z10 (β = κ·0.5…2) and z06 (β = 1, the one strong feature with neither
    a copy nor the interaction) as a fixed anchor above the weak range. Names are 1-based as in
    the spec. Only the two points that bracket δ\* enter the estimate, so z06 matters only when
    δ\* lies above the effect of z10, where the alternative is no estimate at all.
17. **X5 weights every missed gain,** that is, Y chosen when μ ≥ δ\* [3].
18. **Holm's α/m uses m = evaluated tests** [5.2].
19. **A configuration with every component dropped is fitted as the feature-free baseline**
    [4.6, 7.4].
20. **The task key `null` (SPEC 12.1) is read under both spellings.** YAML parses an unquoted
    `null:` key as the null value, so `null: 6` arrives as the key None. The first loader read
    `"null"` only, which silently gave T3 and T4 zero null components; the first T3/T4 run
    showed it (15 and 11 components instead of 21 and 15). A test covers it [12.1].
21. **The smoke task list is fixed by the config** [8.1]. The spec's "plus T4 when cached"
    made the golden files depend on `data_home`; smoke now lists T4 and fails without it.

## Validity criteria: why the A/A design changed

With one A/A pair per unit, the main stage has 240 pairs pooled over the 8 seeded cells
(4 tasks × M2, M3 × R = 30). A calibrated rule then fails V1 most of the time: at exactly 12
false accepts in 240 the Wilson upper bound is 0.085, above 0.075. The bound reaches 0.075 at an
observed rate of 0.05 only from about 406 pairs, and a calibrated rule passes with 80 %
probability only from about 750. With 30 pairs per (cell, k, S), V3's standard error near 0.5 is
0.09, close to its 0.10 tolerance.

Revision 2 takes one pair per D1 configuration: decision seed s against oracle seed 100 + s of
the same configuration on shard s (the full configuration keeps its A/A stream 200–219). Both
streams fit the same training rows, so μ = 0 exactly; it costs one extra prediction per oracle
fit. That gives 1 + p pairs per unit (20, 20, 22, 16), 4,680 pooled for V1, and 480–660 per
(cell, k, S) for V3. Pairs of one (task, replicate) share data and shards, so the intervals come
from a block bootstrap stratified by task. M1 remains excluded: its fits are deterministic, so
an A/A gain there is exactly zero (tested).

The smoke stage cannot pass V5: its audit set has 2,000 rows, so SE(μ) is far above δ\*/4.
