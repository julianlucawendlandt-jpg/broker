# Recoverability core: spec change log

This log records every change made to *Recoverability core: test specification for TDD*
(Nov 12, 2026) while the test suite (`test/`) and the core (`src/core/`) were built. It is kept
by hand, not in git.

Each entry gives:

- the spec section;
- the original text, quoted exactly ("Was");
- the replacement text ("Now");
- why it changed;
- the tests and code it affects.

Entries are in four groups:

- **A. Corrections.** The spec was wrong or contradicted itself, and the text changes.
- **B. Additions.** The spec was silent or ambiguous, and a rule is added.
- **A2. Core change requests.** Generalisations requested by *Data module: test
  specification for TDD* (Nov 13, 2026), CR-1 and CR-2 (SC-07, SC-08), by *Analysis
  service API: specification for TDD* (Nov 13, 2026), CR-3 (SC-09), and by *Feature discovery
  interface: specification for TDD* (Nov 15, 2026), its own CR-1 (SC-45).
- **C. Test-suite changes.** The tests changed but the spec did not.

The last section lists the interface details the tests pin.

**Revision after review (Nov 13, 2026).** A review of the first version of this log found
real defects behind several entries. These entries were rewritten, and each one says what its
earlier version claimed:

- SC-03: per-contrast status;
- SC-04: AC-03 recalibrated;
- SC-05: the dispersion estimator replaced;
- SC-06 (new): verdict and power aligned, AC-08 added;
- SC-11: scale-free rank decision;
- SC-19: superseded;
- SC-26: wording;
- SC-28: failure reporting.

---

## A. Corrections

### SC-01 TR-03: G_eu of pair R2 → R1

- **Section:** Layer 3 `core.transfer`, Tests, TR-03.
- **Was:** "pair\_gain R2→R1, w = 1: unit gains 0 and −2 ln2; G\_rw = −ln2/8; G\_eu = −ln2/16."
- **Now:** "pair\_gain R2→R1, w = 1: unit gains 0 and −2 ln2; G\_rw = −ln2/8; G\_eu = −ln2/8."
- **Why:** The spec defines g\_eu as "mean over entries of gain / reads". Both test units have 8
  reads in R1, so g\_eu = (0/8 + (−2 ln2)/8)/2 = −ln2/8. The headline value printed in the same
  test (G\_eu = −ln2/8 over all four cross entries) only holds with −ln2/8 here. −ln2/16 was an
  arithmetic slip.
- **Affects:** `test_transfer.py::test_tr03_pair_gain_r2_to_r1_and_headline`.

### SC-02 RS-04: shown on Synthetic, not Tiny

- **Section:** Layer 4 `core.resolution`, Tests, RS-04.
- **Was:** "R2 replaced by a copy of R1: r = 1 at every width (why pseudo replicates are not
  allowed here)." (on Tiny, the section's input)
- **Now:** "Synthetic(N = 100, U = 30, R = 2, seed 4), R2 replaced by a copy of R1, reference
  baseline Uniform over 120 positions: r = 1 at widths 1, 2, 4 and 8 (why pseudo replicates are
  not allowed here)."
- **Why:** On Tiny every R1 residual is 0 for w ≥ 2 (that is RS-03), so r is NaN there, not 1.
  Synthetic has non-zero residuals at every width.
- **Affects:** `test_resolution.py::test_rs04_a_copied_replicate_agrees_perfectly`.

### SC-03 ID-06: per-contrast identifiability status

- **Section:** Layer 0 `IdentifiabilityResult`; Layer 4 `core.identifiability`, Tests, ID-06;
  Layer 5 `verdict.modifiers`.
- **Was:** "With se\_max 1 the contrast is WEAKLY\_IDENTIFIED at N = 100."
- **Now:**
  - `IdentifiabilityResult` gains `contrast_status`: name → IDENTIFIED / WEAKLY\_IDENTIFIED /
    NON\_IDENTIFIABLE. The status is NON\_IDENTIFIABLE if the contrast's SE is ∞,
    WEAKLY\_IDENTIFIED if its SE > se\_max, else IDENTIFIED (`identifiability.contrast_status`).
  - ID-06: "With se\_max 1, contrast\_status of a − b is WEAKLY\_IDENTIFIED at N = 100 and
    IDENTIFIED at N = 10⁶, while the model's status stays NON\_IDENTIFIABLE and a + b is
    NON\_IDENTIFIABLE."
  - New verdict modifier WEAKLY\_IDENTIFIED: T9 ran and h's contrast is WEAKLY\_IDENTIFIED. It
    does not change the label (V-01 case l).
- **Why:** `classify` labels a whole model, not a contrast. With occupancy only, TwoRate keeps
  the null direction (1, 1)/√2 at every depth, so the model is NON\_IDENTIFIABLE whatever the
  SE of a − b. The spec's sentence is about the contrast, so the result needs a status per
  contrast.
  - An earlier version of this entry checked the class on a reparameterised one-parameter
    model instead. That passed the test but left the gap open: nothing downstream could see
    a weakly identified contrast.
- **Affects:** `types.IdentifiabilityResult`, `identifiability.contrast_status` / `analyse`,
  `verdict.modifiers`; `test_identifiability.py::test_id06_practical_identifiability`,
  `test_verdict.py` case l.

### SC-04 Calibration of the "weak design" (P-05, AC-03, FC-07)

- **Section:** Layer 4 `core.power` (P-05); Acceptance (AC-03); checked, unchanged:
  `core.forecast` (FC-07).
- **Was (P-05):** "Same template with design U = 20, N = 5: power ≤ 0.15." (δ = 0.5, from P-04.)
- **Now (P-05):** "Same template with design U = 20, N = 5, at δ = 0.1: power ≤ 0.15."
- **Was (AC-03):** "δ = 0.5, U = 20, N = 5, 100 seeds | UNDERPOWERED in ≥ 85".
- **Now (AC-03):** "δ = 0.1, U = 20, N = 5, 100 seeds (delta\_star stays 0.5) | UNDERPOWERED
  in ≥ 85".
- **Why:** A pilot (power.estimate, n\_sim = 100, β = ∞, 20 template seeds each) shows the
  spec's design is not weak at δ = 0.5:

  | N | U | δ | mean power | min–max | seeds > 0.15 | mean forecast |
  |---|---|---|---|---|---|---|
  | 5 | 20 | 0.5 | 0.439 | 0.27–0.53 | 20/20 | 0.374 |
  | 3 | 10 | 0.5 | 0.200 | 0.11–0.26 | 15/20 | 0.142 |
  | 2 | 20 | 0.5 | 0.214 | 0.12–0.35 | 17/20 | 0.182 |
  | 5 | 20 | 0.25 | 0.147 | 0.06–0.28 | 7/20 | 0.129 |
  | 3 | 20 | 0.25 | 0.122 | 0.04–0.22 | 6/20 | 0.096 |
  | 5 | 20 | 0.15 | 0.088 | 0.04–0.15 | 0/20 | — |
  | 5 | 20 | 0.1 | 0.069 | 0.03–0.12 | 0/20 | — |

  (These pilot numbers predate SC-05, so they used the old dispersion estimator. They are at
  β = ∞, where β is passed in directly, so SC-05 does not affect them.)

  - **P-05.** Making the units or reads smaller at δ = 0.5 does not help much: 20 units of 5
    reads still carry a lot of information about a 0.5 log-odds effect. Shrinking δ keeps the
    "small, shallow design" and changes only the effect size. δ = 0.15 reaches the 0.15
    bound in its worst seed, so δ = 0.1 is used for margin. At δ = 0.1 the test checks
    behaviour close to the null (power ≈ α). That is acceptable because AC-08 (SC-06) now
    checks that power is calibrated against the verdict.
  - **AC-03.** At δ = 0.5 this design really does detect the effect in about 44 % of
    datasets, and after SC-06 those datasets are rightly RECOVERABLE. So "UNDERPOWERED in
    ≥ 85" cannot hold at δ = 0.5.
    - An earlier version of this entry kept AC-03 at δ = 0.5. It argued that RECOVERABLE
      "is not the same event" as a simulated detection. That was wrong: the spec's detection
      rule is meant to be the verdict's event. The 19/20 UNDERPOWERED it reported was the
      symptom of the SC-06 defect.
    - With true δ = 0.1 and delta\_star 0.5, the RECOVERABLE rate is about power(0.1) ≈ 0.07.
      Every other seed is UNDERPOWERED, because power at delta\_star (≈ 0.44) is below
      power\_target.
- **FC-07 (unchanged):** an agreement test, not a weakness test. Over 20 seeds the largest
  |forecast − simulated| was 0.152 at (5, 20, 0.5) and 0.146 at (5, 20, 0.25), against the
  0.15 tolerance. That is mostly Monte Carlo noise in the simulated power (n\_sim = 100,
  SD ≈ 0.05); the test's own seed 7 passes. FC-07 only checks forecast against simulation.
  That simulation is in turn checked against the verdict by AC-08.
- **Affects:** `test_power.py::test_p05_weak_design_rarely_detects_the_effect`,
  `test_acceptance.py::test_ac03_small_shallow_design_is_underpowered`.

### SC-05 Dispersion: a moment estimator replaces simulation matching

- **Section:** Layer 2 `core.dispersion`: internal types, `pair_statistic`, `observed_ratio`,
  `simulated_ratio`, `solve_beta`, `interval`; Tests D-01, D-05; new D-06.
- **Was:**
  - "`PairStat` = (D, E₀, K₀, n1, n2)."
  - "`pair_statistic(y1, y2)` → PairStat. p̂ = (y1 + y2)/(n1 + n2); D = Σ (y1/n1 − y2/n2)²/p̂
    over positions with p̂ > 0; E₀ = (K₀ − 1)(1/n1 + 1/n2)".
  - "`observed_ratio(pairs)` → ΣD / ΣE₀".
  - "`simulated_ratio(beta, pairs, seed)` → the same ratio on simulated pairs: per pair,
    p = (y1 + y2 + 0.5)/(n1 + n2 + 0.5·K) and two Dirichlet-multinomial draws with totals
    n1, n2 and concentration beta".
  - "`solve_beta(pairs, seed)` → β̂. ∞ if observed\_ratio ≤ simulated\_ratio(∞); otherwise
    bisection on log β over \[10⁻², 10⁶\], 25 steps, for observed\_ratio =
    simulated\_ratio(β)".
  - "D-01 pair\_statistic, Tiny u1 (R1 vs R2): D = 0.75, E₀ = 0.75. Tiny u2: D = 49/54,
    E₀ = 0.875."
- **Now:**
  - "`PairStat` = (S, Q, n1, n2)."
  - "`pair_statistic(y1, y2)` → PairStat. x = y/n; S = Σ (x1 − x2)²; Q = Σ x1·x2."
  - "`observed_ratio(pairs)` → ΣS / Σ(1 − Q)(1/n1 + 1/n2)." It is about 1 for multinomial
    data and 0 for identical replicates.
  - "`model_ratio(beta, pairs)` → Σ(1 − Q)(φ(n1)/n1 + φ(n2)/n2) / Σ(1 − Q)(1/n1 + 1/n2),
    φ(n) = (n + β)/(1 + β); 1 at β = ∞." This replaces `simulated_ratio`.
  - "`solve_beta(pairs)` → β̂. ∞ if observed\_ratio ≤ 1; otherwise the β with
    observed\_ratio = model\_ratio(β), in closed form, clamped below at 10⁻²." With
    a = 1/(1 + β), φ(n)/n = 1/n + a(n − 1)/n, so the equation is linear in a:
    a = (ΣS − ΣA)/ΣB, where A = (1 − Q)(1/n1 + 1/n2) and B = (1 − Q)((n1 − 1)/n1 + (n2 − 1)/n2).
  - "`interval(pairs, seed, n_boot)`": unchanged (percentile bootstrap over units), with the
    closed form evaluated for every bootstrap weight vector.
  - D-01: "Tiny u1 (R1 vs R2): S = 1/8, Q = 5/16, n = (8, 8). Tiny u2: S = 1/4, Q = 1/4,
    n = (8, 6)." Exact values, worked in fractions.
  - D-05: back to the spec's text ("ci contains 50 in ≥ 40").
  - New D-06: model\_ratio(∞) = 1, model\_ratio decreases in β, and
    model\_ratio(β̂) = observed\_ratio.
- **Why:**
  - **The spec's estimator is biased.** It matches the observed ratio to one simulated
    around a plug-in profile p̂ built from the same counts. The noise in p̂ makes it
    overestimate β by about 9 % (β̂ ≈ 54.5 at β = 50, N = 200, U = 2000). Its bootstrap
    interval is about ±1 % wide, so D-05's coverage test could not pass.
    - Fixes tried within the spec's design all left bias: other pseudo-counts (4–6 %), a
      two-level correction (half), and conditional simulation (biased the other way).
  - **The direction compounds a second problem.** β̂ too high understates overdispersion,
    which overstates n\_eff and therefore power (see SC-06).
  - **The moment estimator needs no plug-in.** Under q ~ Dirichlet(βp), y ~ Multinomial(n, q):
    - E[S] = (1 − Σp²)(φ(n1)/n1 + φ(n2)/n2);
    - E[Q] = Σp² exactly, because the replicates are independent;
    - the summed equation is linear in Q and in a, so it is unbiased at the true β. The only
      bias comes from the map a → β, of order 1/U.
    - Binning keeps the model, because the Dirichlet aggregates over bins.
  - **Measured:**
    - β = 50, 10 seeds: mean β̂ = 50.02, and every interval covers 50 (width about ±1 %).
    - β = ∞: multinomial\_compatible in 10/10.
    - The full D-05 (50 + 50 seeds) passes, in about 45 s instead of 14.6 min.
  - An earlier version of this entry kept the spec's estimator and weakened D-05 to "ci
    contains β̂". That assertion holds almost by construction, so the earlier version
    removed the test without fixing the estimator. This entry replaces it.
- **Superseded:** SC-19 (tabulating the simulated ratio) no longer applies; the estimator does
  not simulate. The seed argument of `solve_beta` is gone.
- **Affects:** `dispersion.py` (rewritten); `test_dispersion.py` D-01, D-05, D-06. In the
  legacy code, `data/synthetic.py` `estimate_concentration` / `calibrate_concentration`
  now return the moment estimate. The report key "simulated\_ratio" in
  `06_synthetic_power.py` became "model\_ratio".

### SC-06 RECOVERABLE is the event that power counts

- **Section:** Layer 3 `transfer.consistency`; Layer 5 `verdict.modifiers`, rule 4; new
  acceptance test AC-08; V-01 cases j, k; TR-09.
- **Was:**
  - "`consistency(ci_rw, cross_pair_gains)` → TRUE if ci\_rw lower bound > 0 and every cross
    pair g\_rw > 0; FALSE if lower bound > 0 and some cross pair g\_rw ≤ 0; NA if lower
    bound ≤ 0."
  - "4. p ≤ alpha otherwise → UNDERPOWERED with TRANSFER\_INCONSISTENT."
  - "TRANSFER\_INCONSISTENT (transfer\_consistent = FALSE)" in `modifiers`.
  - The power section says the detection rule "makes the simulated rule demand what the
    verdict demands".
- **Now:**
  - "`consistency(cross_pair_gains)` → TRUE if every cross pair g\_rw > 0; FALSE if some
    cross pair g\_rw ≤ 0; NA if there is no cross pair or some g\_rw is undefined." The
    interval no longer gates consistency; it stays in the evidence.
  - "4. p ≤ alpha otherwise → UNDERPOWERED." TRANSFER\_INCONSISTENT now comes only from
    `modifiers`, that is when transfer\_consistent = FALSE.
  - New modifier TRANSFER\_IMPRECISE: T4 ran and ci\_rw's lower bound is ≤ 0 (or undefined).
    It does not change the label.
  - New AC-08: "δ ∈ {0.5, 0.25}, U = 20, N = 5, delta\_star = δ, 100 seeds: the share of
    RECOVERABLE labels is within 3 binomial standard errors of the mean T7 power."
    Both designs pass (run of Nov 13, 2026), and so does AC-03 at δ = 0.1. The test does not
    print the two rates; they would have to be logged to be quoted here.
  - TR-09 table: (0.02, 0.03) → TRUE; (0.02, −0.01) → FALSE; (0.02, 0) → FALSE;
    (0.02, NaN) → NA; () → NA.
- **Why:**
  - **The two rules disagreed.** Power counts a dataset as detected when
    S = min over cross pairs of g\_rw beats a simulated null. The verdict also demanded a
    bootstrap interval with lower bound > 0. With 20 units that interval is wide.
  - **Measured on 12 seeds at δ = 0.5, U = 20, N = 5:**
    - S > threshold: 5/12, matching T7 power ≈ 0.43;
    - p ≤ α and every cross pair > 0: the same 5 seeds;
    - lower bound > 0: only 1 seed.

    So power said ≈ 0.43 while RECOVERABLE happened about 1 time in 12. A power of 0.8 would
    have overstated the real chance of RECOVERABLE by a wide margin. ABSENT\_AT\_ADEQUATE\_POWER
    would then call effects absent that the analysis could rarely have shown.
  - **Rule 4 tagged imprecision as inconsistency.** It added TRANSFER\_INCONSISTENT for NA,
    that is an interval reaching 0 with every cross pair positive. That was the most common
    path in the diagnostic. It also contradicted the spec's own modifier definition (FALSE
    only).
  - **The cheaper alignment was chosen.** The verdict now uses the simulation's event:
    permutation p ≤ α plus every cross pair > 0. The alternative, running the full verdict
    (permutation test and bootstrap) inside every simulated dataset, would multiply T7's cost
    by about n\_perm.
  - **AC-08 is the test that was missing.** It checks that simulated power predicts the
    empirical RECOVERABLE rate.
- **Affects:** `transfer.consistency` / `run`, `verdict.modifiers` / `decide`;
  `test_transfer.py` TR-09, `test_verdict.py` cases j–k, `test_acceptance.py` AC-03, AC-08.

---

## A2. Core change requests from the data module and API specs

### SC-07 MULTI\_CATEGORICAL features (data spec CR-1)

- **Section:** Layer 0 `core.types` (`Feature`, `_check_feature`); Layer 2
  `models.design_matrix`, `simulate._effect`. Requested by *Data module: test specification
  for TDD* (Nov 13, 2026), CR-1.
- **Was:** "kind ∈ {BINARY, CATEGORICAL, CONTINUOUS}".
- **Now:**
  - New kind MULTI\_CATEGORICAL(levels). Per unit an integer array of shape (L, m), each entry
    a level in 0..levels−1 or −1 for none. `n_columns` = levels.
  - `design_matrix` puts a 1 for every non-negative entry of a row; a level repeated in one
    row adds up (2 in that column).
  - `_check_feature` requires a 2-D array with m ≥ 1 per unit, the same m in every unit
    (added), integer values, and the range −1..levels−1. Every violation is listed.
  - `simulate._effect` sums the coefficient over a row's active levels.
  - `permute_feature` is unchanged; it already moves whole rows.
  - **Added: sparse Gram above a size limit.** The GLM's weighted information X′ diag(w) X is
    built from precomputed pairs of non-zero columns per row. Their number grows with the
    square of the non-zeros per row: the sliding-window feature alone has 21 per row, so 20,000
    leaders of 300 nt would need over 10⁹ pairs. Above `models.PAIR_LIMIT` = 20,000,000 pairs,
    the Gram matrix is computed as a sparse product instead. The result is the same matrix
    (CR1-05).
- **Why:** The sliding-window feature has 84 levels with 21 active per position. As a dense
  CONTINUOUS feature it would take about 4 GB for 20,000 leaders. Stored as indices it takes
  L × 21 integers.
- **Tests:** `test_cr1_multi_categorical.py`. CR1-01 to CR1-04 as in the data spec, plus:
  - CR1-03 checks "no L × levels array" by building a feature with 10¹² levels;
  - CR1-03b (added): out-of-range values and a 1-D array are both listed;
  - CR1-05 (added): the sparse Gram equals the pair Gram;
  - CR1-06 (added): the planted effect sums over a row's active levels.
- **Affects:** `types.FEATURE_KINDS`, `Feature`, `_check_feature`; `models._design_matrix`,
  `models._RowPattern`, `models.PAIR_LIMIT`; `simulate._effect`.

### SC-08 Hypothesis bundles and plants (data spec CR-2)

- **Section:** Layer 0 `AnalysisSpec`; Layers 3–6 `nulls`, `forecast`, `power`, `verdict`,
  `planner`. Requested by the data spec, CR-2.
- **Was:** A hypothesis is one feature. The candidate is `GLM(cov, [h])`. Power and the
  forecast plant the scalar `delta_star` on that feature.
- **Now (as requested):**
  - `AnalysisSpec.bundles`: name → tuple of distinct component features (default empty).
  - `AnalysisSpec.plants`: name → {component: coefficient vector} (default empty). A plant
    naming a feature outside the hypothesis's components raises InvalidSpec when the spec is
    built. Vectors are stored as tuples of floats.
  - The planner's candidate is `GLM(cov, components(h))`. `check_preconditions` raises
    InvalidSpec naming every missing component together with its bundle.
  - `nulls.permute_features(features, groups, seed, j)` applies one permutation per (j, unit)
    to every component. `nulls.run(..., components=)` overrides all components jointly.
    `permute_feature` is `permute_features` of one feature, and its draws are unchanged.
  - `forecast`: d = the sum of the components' `n_columns`. s = bᵀ Iₕ b / (2 ΣN), with b the
    stacked plant and Iₕ the Schur-complement matrix (`forecast.information_matrix`). For one
    column with plant δ this is exactly s = ½ δ² ī.
  - `power.estimate(..., plants=)` simulates the given (component, vector) pairs. The default
    is [(h, delta)].
  - `verdict`: RESOLUTION\_LIMITED uses the shortest run over all components.
- **Now (differs from the request):**
  - **`components` is a method.** It is `spec.components(h)`, not a function
    `components(spec, h)`.
  - **Plants for any hypothesis.** The request keys plants by bundle name. Here `plants` may
    name any hypothesis, bundled or not. This lets a multi-column single feature have a plant.
  - **Which plant is used (`planner.plant`):**
    1. `spec.plants[h]` if given; a component it omits gets zeros.
    2. Otherwise, a single one-column feature gets (delta\_star,).
    3. Otherwise there is no plant, and T6 and T7 are SKIPPED(NO\_PLANT). This includes a
       single multi-column feature without a plant.

    Before this change, such a feature reached T7 with a scalar δ for a vector of levels. The
    simulation failed, and the forecast summed the information over levels (δ² tr Iₕ). Neither
    is a defined effect.
  - **Plant lengths are checked.** `check_preconditions` raises InvalidSpec if a plant
    vector's length differs from its feature's `n_columns`.
  - **The trace fallback stays.** `forecast` called directly with several columns and no plant
    still uses δ² tr(Iₕ). The planner never reaches this path.
- **Test amendments:**
  - **CR2-02.** The request uses TinyRibo built by the data module. The core must not depend
    on the data module, so the core test uses a neutral fixture with the same block layout
    (10, 4, 4, 3 levels). The TinyRibo version of the check is in the data tests.
  - **CR2-06.** The request names the bundle P = ("pause",). Every task's seed is
    derive(spec.seed, task, hypothesis name), so a bundle named P draws other random numbers
    than pause. Bootstrap intervals, permutations and simulations then differ, and the test
    could not pass. The bundle is therefore named "pause" = ("pause",). The test also checks,
    for the bundle named P, everything that draws no random numbers: the T6 forecast, the T4
    per-pair gains and the T5 g\_obs. It runs in about 30 s and is marked slow.
  - **CR2-01 (added):** a plant of the wrong length.
  - **CR2-05 (added):** a single multi-column feature without a plant is NO\_PLANT, and with
    a plant T6 and T7 run.
- **Tests:** `test_cr2_bundles.py`, CR2-01 to CR2-06.
- **Affects:** `types.AnalysisSpec`; `nulls.permute_features`, `nulls.run`;
  `forecast.information_matrix`, `signal_from_plant`, `stacked_plant`, `forecast`;
  `power.estimate`; `verdict._shortest_run`, `modifiers`, `decide`; `planner.plant`,
  `check_preconditions`, `_Context.models`, `_t5`, `_t6`, `_t7`, `_t10`, `_t11`.

### SC-09 Planner progress callback (API spec CR-3)

- **Section:** Layer 6 `planner`. Requested by *Analysis service API: specification for TDD*
  (Nov 13, 2026), CR-3.
- **Was:** `planner.run(ds, spec)` and `planner.execute(plan, ds, spec)`.
- **Now (as requested):** `planner.run(ds, spec, on_event=None)` and
  `planner.execute(plan, ds, spec, on_event=None)`. After each node's TaskOutcome is recorded,
  `on_event(outcome)` is called. An exception raised by the callback is caught and ignored, and
  never changes an outcome.
- **Details (the request is silent):**
  - The callback is called once per node, in plan order, with the very TaskOutcome stored in
    the ResultSet. This includes SKIPPED and FAILED nodes.
  - `run` passes the callback through to `execute`. `assemble` and `check_preconditions` are
    unchanged, so a precondition error (InvalidSpec) is raised before any callback.
- **Test amendments:** PL-06 and PL-07 run the planner on the PL-01 dataset, PL-07 three
  times, about 80 s together. Like PL-04 and PL-05, which also run the planner, they are
  marked slow.
- **Tests:** `test_planner.py`, PL-06 and PL-07.
- **Affects:** `planner.execute`, `planner.run`.

---

## B. Additions (the spec was silent or ambiguous)

### SC-10 Precondition NO\_HELD\_OUT\_GROUP

- **Section:** Layer 6 `core.planner`, Preconditions.
- **Was:** No row for datasets whose units all share one group.
- **Now:** New row after "Fewer than 2 independent replicates": "Fewer than 2 groups (or
  spec.n\_folds < 2) → T4, T5, T7 SKIP(NO\_HELD\_OUT\_GROUP). The NO\_CROSS\_PAIR /
  NO\_DISPERSION skips of the previous row take precedence."
- **Why:** With one group there is one fold, and every training set is empty, so T4 would fail.
  Verdict rule 1 (T4 or T5 did not run) then labels the hypothesis NOT\_EVALUATED. That is the
  right label, but it should come from an explicit skip reason, not from a failure. T7 needs
  folds on the simulated data for the same reason.
- **Affects:** `planner.check_preconditions`. Also see SC-40 (AC-05 data).

### SC-11 Null directions are decided on the scaled information

- **Section:** Layer 4 `core.identifiability`, Units, `spectrum`, `standard_errors`,
  `contrast_se`, `rank_candidates`.
- **Was:** "`rank_candidates(model, theta, N, channels, candidates)` → candidates ordered by
  λ\_min of the information after adding each one, descending; ties by name ascending". The
  spec gives no rule for when an eigenvalue counts as zero.
- **Now:**
  - "`spectrum` reports the eigenvalues of I. Null directions are the null space of the
    scaled information D^−½ I D^−½, D = diag I. A scaled eigenvalue is zero when it is
    ≤ tol × the largest scaled eigenvalue, tol = 1e-8. A parameter with D = 0 is a null
    direction. The null space is mapped back to parameter coordinates, orthonormalised, and
    each vector is signed so its first non-zero component is positive."
  - "`standard_errors` and `contrast_se` use the generalised inverse D^−½ (scaled)⁺ D^−½. For a
    contrast orthogonal to every null direction, c'Gc equals c'I⁺c."
  - "`rank_candidates`: λ\_min is taken as 0 whenever `spectrum` finds a null direction;
    ties by name ascending."
- **Why:**
  - A relative cutoff on I itself depends on the parameters' units. With one parameter in
    units a million times smaller, a well-determined model would look singular. Scaling by
    the diagonal (a Jacobi preconditioner) makes the rank decision unit-free.
  - Adding C\_0 or C\_ab leaves λ\_min = 0 in exact arithmetic. With a central-difference
    jacobian the two values land on either side of zero, at about 1e-9. So C\_ab could sort
    above C\_0 whatever the name tie-break. The jacobian noise is about 1e-11 relative, and
    1e-8 is well above it.
  - A review pointed out the scale dependence of the earlier version, which applied
    tol × λ\_max to I itself.
- **Affects:** ID-04; new ID-08 (rescaling a parameter by 10⁻⁶ … 10⁶ changes neither the null
  space nor the contrast SEs; a rank-1 matrix with scales 1 and 10¹² has its exact null
  vector found); `identifiability.spectrum`, `_ginv`, `TOL`.

### SC-12 Fold assignment tie-break and order-free unit lists (AC-07)

- **Section:** Layer 1 `core.folds`, `assign`, `eligible`, `split`; Layer 3 `transfer`
  `bootstrap_ci`; `nulls.permute_feature`.
- **Was:** "Largest group first into the least-loaded fold; ties to the lowest fold index".
- **Now:**
  - "Largest group first, groups with equal totals in order of group name, into the
    least-loaded fold; ties to the lowest fold index."
  - Added: "`eligible` and `split` return unit ids sorted by id."
  - Added: "`bootstrap_ci` resamples units in sorted id order."
  - Added: "`permute_feature` keys its generators by unit id."
- **Why:** AC-07 needs identical p and g\_rw (to 1e-12) when units are listed in reverse order.
  Unordered tie-breaks change the folds. Unit order would also change the row order of every
  fit, and so the floating-point rounding, and it would change bootstrap draws and permutation
  streams. With canonical ordering, a reordered dataset gives bitwise-identical fits.
  AC-07's tolerance therefore stays at 1e-12 rather than being loosened to 1e-9. Confirmed:
  AC-07 passes at 1e-12.
  - The simulation depths are drawn in unit-id order for the same reason (SC-30).
- **Affects:** `folds.greedy_partition`, `folds.eligible`, `folds.split`,
  `transfer.bootstrap_ci`, `nulls.permutation_groups` / `permute_feature`.

### SC-13 Wilson interval is clamped to [0, 1]

- **Section:** Layer 4 `core.power`, `wilson`.
- **Was:** "`wilson(k, n)` → 95 % Wilson interval for k of n".
- **Now:** "`wilson(k, n)` → 95 % Wilson interval for k of n, clamped to [0, 1]."
- **Why:** For k = 0 the textbook formula gives a lower bound of about ±1e-17, so P-02's
  "lower bound 0" holds only after clamping.
- **Affects:** P-02.

### SC-14 One Design type

- **Section:** Layer 0 `core.types`, plus every use of a design (simulate, power, forecast,
  design).
- **Was:** The spec writes "design.depth = fixed N or multiplier m" and "Design(R, m)" without
  defining the type.
- **Now:** New input type row: "`Design` | `R` (libraries); exactly one of `N` (fixed depth per
  unit) and `m` (multiplier on the template unit's mean total over independent replicates)".
  `design.enumerate_designs` returns Design(R, m). The planner's observed design for T6/T7 is
  Design(R = number of independent replicates, m = 1).
- **Why:** The tests used both `Design(R=2, N=200)` and `choice.design.m`, so one type has to
  carry both.
- **Affects:** `types.Design`; S-01..S-04, P-03..P-07, FC-06/07, DS-01..04, V-01.

### SC-15 Value equality of result types

- **Section:** Layer 0 `core.types`.
- **Now (added):** "Types holding arrays (Feature, ReplicatedCounts, every result type,
  ResultSet) compare by value. Arrays are compared element-wise and NaN equals NaN. Mappings
  compare by key, regardless of insertion order."
- **Why:** P-03 and PL-05 compare results with `==`. Dataclass equality raises or misbehaves on
  NumPy fields, and resolution curves can legitimately hold NaN.
- **Affects:** `types.values_equal`, `types.Record`.

### SC-16 Precedence of skip reasons in execute

- **Section:** Layer 6 `core.planner`, `execute`.
- **Was:** "A task that raises is FAILED with the exception text; its dependants are
  SKIPPED(UPSTREAM\_FAILED); independent tasks continue. A dependant whose input was SKIPPED is
  SKIPPED with the same reason, except T10, which always runs and reads the skips".
- **Now:** As before, plus:
  - "UPSTREAM\_FAILED takes precedence over an inherited skip reason and over T11's own
    condition. It also propagates: a dependant of an UPSTREAM\_FAILED skip is
    UPSTREAM\_FAILED."
  - "T11 runs only when the T10 label is not RECOVERABLE; otherwise SKIPPED(RECOVERABLE)."
- **Why:** In PL-04, T6 fails. If T10 then says RECOVERABLE, T11 has two possible skip reasons.
  The test expects UPSTREAM\_FAILED. The reason "RECOVERABLE" names the spec's condition "if
  label is not RECOVERABLE" in the data-flow tree.
- **Affects:** PL-04; `planner.execute`.

### SC-17 R-03 canonical encoding

- **Section:** Layer 1 `core.rng`, `stable_hash`.
- **Was:** "BLAKE2b of a canonical encoding".
- **Now:** "BLAKE2b with an 8-byte digest of `json.dumps(list(keys), separators=(",", ":"),
  ensure_ascii=False).encode("utf-8")`, read as a little-endian unsigned integer. Reference:
  stable\_hash(("a", 1)) = 6122212360037925922."
- **Why:** R-03 needs a fixed reference value, so the encoding has to be fixed.

### SC-18 dataset\_information profiles the baseline on the summed information

- **Section:** Layer 4 `core.forecast`, `dataset_information`.
- **Was:** "→ Σ over units of information, I\_tot, and per-read ī = I\_tot / ΣN" (with
  `information` the per-unit Schur complement).
- **Now:** "→ I\_tot = the Schur complement, for the hypothesis columns, of the binned Fisher
  information summed over units in the basis [baseline columns, hypothesis columns]
  (`models.fisher_information`), and ī = I\_tot / ΣN. `information(p, h, Z, N)` keeps its
  per-unit definition."
- **Why:** The baseline coefficients (for example one per position of `pos`) are shared by all
  units. Profiling them out of each unit separately is wrong: a per-position one-hot Z spans
  every direction of a single unit, so every per-unit term, and the sum, would be 0 (the FC-02
  "Z containing h" case). The shared-parameter information is the Schur complement of the
  summed information. This also makes forecast and models use one Fisher implementation
  (MO-08 = FC-02).
- **Affects:** `forecast.dataset_information`, FC-07.

### SC-19 (superseded by SC-05)

- An earlier version of this entry tabulated the simulated ratio on a log grid of β, so that
  `solve_beta` and the bootstrap did not re-simulate. The moment estimator of SC-05 does not
  simulate at all, so the table, `simulated_ratio` and its seed were removed.

### SC-20 Extra arguments of power.estimate and power.simulate\_transfer

- **Section:** Layer 4 `core.power`, Units.
- **Was:**
  - "`estimate(template, base, h, delta, beta, design, …, n_sim, alpha, seed)`"
  - "`simulate_transfer(template, base, plants, beta, design, keys, n_folds, bin_map,
    min_total, seed)`"
- **Now:**
  - "`estimate(template, base, h, delta, beta, design, baseline, candidate, n_folds, bin_map,
    min_total, n_sim, alpha, seed)`"
  - `simulate_transfer` and `null_statistic` also take `baseline` and `candidate`, the models
    scored inside every simulated transfer.
- **Why:** The detection statistic is the transfer gain of a candidate over a baseline, so both
  models must be passed in. `base` is the fitted baseline profile that the simulation plants
  into, which is a different object.

### SC-21 Missing stratum is refused

- **Section:** Layer 6 `core.planner`, Preconditions, first row.
- **Was:** "A hypothesis or baseline covariate named in the spec is missing from the dataset →
  refuse: raise InvalidSpec listing every missing name".
- **Now:** "A hypothesis, baseline covariate or stratum named in the spec is missing from the
  dataset → refuse: raise InvalidSpec listing every missing name".
- **Why:** T5 cannot permute within a stratum that does not exist. It is better to refuse up
  front than to fail inside T5.

### SC-22 Working bin width and observed design of the planner

- **Section:** Layer 6 `core.planner`, `execute`.
- **Now (added):**
  - "T3, T4, T5 and T7 use the finest bin map of T1 (the smallest spec.bin\_width)."
  - "T6 and T7 use the observed design Design(R = number of independent replicates, m = 1) and
    the baseline fitted on all independent replicates pooled (through the hypothesis'
    FitCache)."
  - "T11's base\_reads is the mean read total per independent library."
- **Why:** The spec names these inputs ("BinMap", "observed design", "base\_reads = mean reads
  per library") without saying which one.

### SC-23 forecast: N and K

- **Section:** Layer 4 `core.forecast`, Notation and `forecast`.
- **Now (added):**
  - "N = Σ\_u N\_u, the expected reads of one library under the design (N\_u = design.N, or
    m × the template unit's mean total)."
  - "K = the number of groups (the default number of folds)."
  - "F = Σ\_u N\_u φ(N\_u, β) / Σ\_u N\_u."
  - "d = the number of columns of the hypothesis feature."
- **Why:** The notation names these quantities but not how to obtain them from the template
  and design. One library matches the detection statistic, which scores each cross pair on
  one test library.

### SC-24 A View may pool replicates

- **Section:** Layer 0 `core.types`, View; Layer 1 `folds.make_view`.
- **Was:** "View: dataset, replicate id, unit ids, BinMap, channel".
- **Now:** "View: dataset, replicate id or tuple of replicate ids (counts summed), unit ids,
  BinMap, channel".
- **Why:** `resolution.pooled_baseline` fits "on all independent replicates pooled". T9 fits
  the mechanistic model the same way.

### SC-25 Thinning keys

- **Section:** Layer 1 `core.thinning`, `thin_dataset`, `thin_nested`.
- **Was:** "every (replicate, unit) array thinned under keys (replicate, unit)".
- **Now:** "every (replicate, channel, unit) array thinned under keys (prefix…, replicate,
  channel, unit). `thin_nested` uses prefix ("nested", k) for step k."
- **Why:** Without the step index, every nested step would reuse the same binomial stream.
  Without the channel, two channels of one unit would share their stream.

### SC-26 FitCache key

- **Section:** Layer 2 `core.models`, `FitCache.get_or_fit`.
- **Was:** "key (model\_key, replicate, unit ids, bin width)".
- **Now:** "key (model\_key, dataset identity, replicate(s), unit ids, bin width, channel)".
  Dataset identity is `id(dataset)`, and the cache holds a reference to every dataset it has
  keyed. An id can therefore not be reused by another object while its entries exist.
  The same holds for the layout and design-matrix memos (`_IdentityLRU` keeps the keyed
  objects alive with each entry) and for the `logprob` memo (it stores the dataset and checks
  `is`).
- **Why:** One cache can see several datasets: resolution scores thinned copies, and caches may
  be shared. Without the dataset in the key, a fit on one dataset would be returned for
  another. A content hash would also be correct, but it would hash every simulated dataset
  (thousands per power estimate) to protect against something the references already rule
  out.
- **Note:** a review suggested that `id()` can give stale hits after garbage collection. That
  cannot happen here, because the keyed objects are never collected while their entries live.
  The wording above was made explicit for that reason.

### SC-27 Percentile intervals by order statistics

- **Section:** `transfer.bootstrap_ci`, `dispersion.interval`, `resolution.pair_curve`.
- **Now (added):** "Percentile interval = (s\_(⌊0.025(n−1)⌋), s\_(⌈0.975(n−1)⌉)) of the sorted
  bootstrap values, NaN values dropped; no interpolation."
- **Why:** Interpolation between ∞ and ∞ gives NaN, but bootstrapped β̂ can be ∞. Order
  statistics also make TR-08's degenerate interval exactly equal to G\_rw.

### SC-28 newton\_solve: stopping rule, failure reporting, GLM starting point

- **Section:** Layer 2 `core.models`, `newton_solve`, `GLM.fit`, `Mechanistic.fit`; Layer 0
  exceptions.
- **Now (added):**
  - Curvature is the (expected) information, so for a GLM the step is Fisher scoring.
  - Default tol = 1e-12 on the per-read objective. The solver is converged when a step's
    decrease is below tol:
    - either the predicted decrease −½·gᵀ·step of the full Newton step, in which case that
      step is taken without another evaluation;
    - or the realised decrease of an accepted step, in which case the step is kept.
  - It is not converged (info["converged"] False, with info["reason"]) when:
    - the value or gradient is not finite;
    - the Newton step is not a descent direction (predicted decrease < −tol, i.e. the
      information is not positive definite);
    - max\_iter is reached;
    - or step halving down to length 1e-10 finds no decrease while the predicted decrease is
      still ≥ 1e-9. Below 1e-9 that failure is rounding at the optimum and counts as converged.
  - `GLM.fit` and `Mechanistic.fit` raise `FitDidNotConverge` (a `CoreError`) when the solver
    did not converge. The planner records the task as FAILED with that message, and its
    dependants as SKIPPED(UPSTREAM\_FAILED).
  - `GLM.fit` starts every categorical covariate block at its centred log pooled frequencies,
    and every other coefficient at 0.
- **Why:** A tight tolerance keeps fits reproducible to rounding. The starting point is the
  exact optimum of a per-position baseline. It halves the number of Newton iterations without
  changing the optimum, and the acceptance tests run thousands of fits.
  - An earlier version reported a failed line search as converged. A NaN objective failed
    every comparison, ran down to the smallest step and was then called converged, so failures
    were hidden. The predicted-decrease rule also accepted a non-descent step as convergence,
    because −½·gᵀ·step < tol holds when the step points uphill. Both are now reported.
- **Affects:** `models.newton_solve`, `types.FitDidNotConverge`; new test MO-05b.

### SC-29 Verdict details

- **Section:** Layer 5 `core.verdict`.
- **Now (added):**
  - "`decide(h, outcomes, spec, feature=None)`; the planner passes the feature of h."
  - "RESOLUTION\_LIMITED: T8 ran, and the shortest interior run of constant feature value is
    shorter than the full-depth (fraction 1) effective width, or that width is NONE."
  - "Rule 1 reason: the skip reason of T4 (else T5), or UPSTREAM\_FAILED if it failed."
  - Rule 4 and the TRANSFER\_INCONSISTENT / TRANSFER\_IMPRECISE / WEAKLY\_IDENTIFIED
    modifiers: see SC-06 and SC-03. (An earlier version added TRANSFER\_INCONSISTENT for NA;
    SC-06 removed that.)
  - "POWER\_UNKNOWN and POWER\_FROM\_FORECAST are computed for every label."
  - "Evidence also carries power\_source."
- **Why:** The spec defines RESOLUTION\_LIMITED as "the feature of h changes value at spacings
  below the full-depth effective width", which needs the feature values that `decide`'s
  arguments did not carry. The other points make the rules total (every input gives a label).

### SC-30 Simulation details

- **Section:** Layer 2 `core.simulate`; Layer 4 `core.power`.
- **Now (added):**
  - "draw\_depths with a multiplier uses one generator derive(seed, "depth") and draws the
    units' Poisson depths in unit-id order. The depths therefore do not depend on the order of
    units in the template (needed by AC-07). Both replicates share the depths."
  - "If β·p is so small that every gamma draw underflows to 0, q puts all mass on one
    position drawn with probability p (the Dirichlet limit)."
  - "simulate\_transfer's S is −∞ if a cross pair scores no unit."
  - "dataset seeds are derive(seed, "null"|"alt", j) turned into an integer seed."
- **Why:** These are edge cases (q would be NaN, or min over pairs would be NaN) and seed
  plumbing that the spec leaves open.

### SC-31 Mechanistic models

- **Section:** Layer 2 `core.models`, `Mechanistic`; Layer 4 identifiability; planner T9.
- **Now (added):**
  - "`Mechanistic(fn, theta0, prior_sd, jac=None)`: fn(θ) gives the occupancy logits of a unit,
    and every unit must have that length. The gradient uses `jac` when given, else central
    differences (not autodiff). The prior is N(θ₀, prior\_sd²)."
  - "`Channel(name, kind, fn, depth)`; a POISSON fn may return one mean or several."
  - "Mechanistic reference in ReplicatedCounts.mechanistic: name → mapping {model,
    parameters (names, in θ order), channels, candidates}. Hypothesis h maps to the parameter
    of the same name; T9 runs only if some reference has it (else
    SKIP(NO\_MECHANISTIC\_MODEL))."
  - "T9 analyses at θ fitted on all independent replicates pooled, with N = mean reads per
    library, contrasts {h: unit vector of that parameter}."
- **Why:** The spec does not define how a hypothesis maps to a mechanistic parameter, where
  candidate channels come from, or at which θ and N T9 analyses. No autodiff library is a
  dependency.

### SC-32 InvalidDataset checks

- **Section:** Layer 0 `core.types`, T-02.
- **Now (added):** Besides the four checks of T-02, construction also rejects:
  - duplicate replicate or unit ids;
  - unknown replicate kinds;
  - a PSEUDO parent that is not an independent replicate;
  - length < 1 or anchor outside [0, L);
  - counts for unknown replicates or channels, and missing (replicate, channel) arrays;
  - features or strata whose arrays do not match the units.

  Every violation is listed.
- **Why:** These are the invariants the other modules rely on. T-02's single-violation cases
  still produce exactly one violation each.

### SC-33 Permutations release their design matrices

- **Section:** Layer 3 `core.nulls`, `run`; Layer 2 `core.models`, design-matrix memo.
- **Now (added):**
  - "`models.release_designs(features)` drops every memoised design matrix built from any of
    `features`."
  - "`nulls.run` releases the design matrices of permutation j once g\_null[j] is computed."
- **Why:** Each permutation creates new Feature objects, and the memo (an LRU of 256 entries,
  keyed by feature identity) cannot reuse them after that permutation. Each entry keeps its
  `_RowPattern`, whose pair arrays grow with the square of the non-zeros per row. On the MPRA
  dataset (20,000 leaders, KOZAK: 6 non-zeros and 36 pairs per row) that is about 700 MB per
  permutation, and T5 ran out of memory long before 256 entries. Within a permutation the
  memo is still used (both training replicates share a design), so no result and no fit count
  changes.
- **Affects:** `models.utils.layout._IdentityLRU.discard`,
  `models.utils.design.release_designs`, `nulls.run`;
  `test_nulls.py::test_n07_permutations_release_their_design_matrices`.

### SC-47 Evidence from held-out groups, a between-unit null, Holm's correction

- **Section:** Layer 0 `AnalysisSpec`, `NullResult`; Layer 1 `folds.split`; Layer 2
  `dispersion`, `simulate`; Layer 3 `transfer`, `nulls`; Layer 4 `power`; Layer 5 `verdict`;
  Layer 6 `planner`.
- **Why:** The core took its evidence only from transfer across independent replicates, and
  its null only shuffled positions within a unit. Data observed once per unit (single
  observations of many units, grouped by what they share, such as repeated runs of the same
  case, sessions of the same user, measurements of the same subject) had no cross pair, so
  every hypothesis was NOT\_EVALUATED (NO\_CROSS\_PAIR). Where a feature varies between the
  units of a group, a feature that only follows a property of the group (it is set more often
  in hard groups) predicts the outcome without causing it; the within-unit null keeps which
  units carry it and passes it (the calibration test below: 10 of 10 datasets at p ≤ 0.05).
  Discovery tests many hypotheses at once, and nothing corrected for that.
- **Now (added; every default is the original behaviour, and a spec at the defaults keeps its
  content hash):**
  - **`AnalysisSpec.evidence`**: `REPLICATES` (default) or `GROUPS`. Under `GROUPS` the
    headline pairs are the within-replicate pairs: models are fitted on the training folds'
    groups and scored on held-out groups of the same replicate (`transfer.headline`). One
    independent replicate is enough. A test unit needs `min_total` in the scored replicate
    only (`folds.split(..., test_replicate)`). The interval resamples groups, not units
    (`transfer.bootstrap_ci(..., cluster_of)`). Consistency is over the headline pairs.
  - **T3 under `GROUPS`** is the concentration of group profiles,
    `dispersion.between_groups`: every group draws one profile q\_g ~ Dirichlet(β p) shared by
    its units in every replicate. The Pearson statistic of the group's pooled counts against
    the pooled baseline's expected counts has E[X] = (L − 1)(1 + a(N − 1)), a = 1/(1 + β), the
    same linear form as SC-05's moments, so β has the same closed form; the interval resamples
    groups. If no group has two counts, β cannot change any count's distribution and is
    reported as ∞ exactly.
  - **T7 under `GROUPS`** is `power.estimate_groups`: datasets from
    `simulate.simulate_groups` keep the template's replicates and per-replicate totals (a unit
    observed once stays observed once), draw one profile per group, and S is the minimum over
    the within-replicate pairs.
  - **T6 and T11 under `GROUPS`** are SKIPPED(NOT\_APPLICABLE): they forecast read depth and
    libraries, which this evidence does not vary. T8 is unchanged (it needs two replicates).
  - **`AnalysisSpec.null`**: `POSITIONS` (default) or `UNITS`. `UNITS` moves whole per-unit
    values between units with one joint permutation for a bundle's components
    (`nulls.unit_blocks`, `nulls.permute_units`): within each group when the hypothesis
    differs between the units of at least one group (`UNITS_WITHIN_GROUPS`); otherwise whole
    groups are shuffled (`GROUPS`), which cannot separate the hypothesis from anything else
    that differs between groups. The result is a `UnitsNullResult` (a `NullResult` with
    `scheme` and `informative_groups`), so results of the `POSITIONS` null keep their
    encoding. `UNITS` takes no `strata`.
  - **`AnalysisSpec.multiplicity`**: `NONE` (default) or `HOLM`. T10 uses the Holm-adjusted
    p over the spec's hypotheses whose T5 ran (`verdict.holm`). The plan's order already puts
    every T5 before the first T10.
  - **Verdict evidence** gains `p_adjusted` (with `HOLM`) and `null_scheme`,
    `informative_groups` (with the `UNITS` null). The labels and modifiers are unchanged.
  - **Shapes** (`planner.shape_problems`, InvalidSpec): under `GROUPS` the units of a group
    share length and anchor; under the `UNITS` null every unit does.
  - The frozen planning signatures (RG-02) and result digests (RG-06) are unchanged:
    `simulate.simulate` and `power.estimate` keep their signatures, and the group variants are
    new functions.
- **Service:** `AnalysisSettings` gains the three optional fields, so they appear in an
  adapter's settings list with their defaults; `frontend/openapi.json` and the generated
  client types are regenerated (additive).
- **Tests:** `test/test_core_groups.py`. Fast tests: spec hash and validation, Holm,
  preconditions, transfer on one replicate, the clustered interval, both null schemes and
  their independence of unit order, group dispersion (β recovered, ∞ for single counts),
  simulation keeping totals, a full run. Slow tests: a planted unit-level effect is
  RECOVERABLE, a marker following hard groups is not, a planted group property is RECOVERABLE
  under the `GROUPS` scheme; calibration over 40 datasets (p ≤ 0.05 at most 6 of 40 for a
  group label and for the marker, and the `POSITIONS` null rejects the marker in at least 8
  of 10).

### SC-48 Enough permutations for Holm's correction

- **Section:** Layer 6 `planner` (T5).
- **Why:** The permutation p is at least 1 / (n\_perm + 1), so with `multiplicity = HOLM` the
  smallest adjusted p is m / (n\_perm + 1) over the spec's m hypotheses. At the default
  n\_perm = 99 that is 0.06 for 6 hypotheses and 0.36 for 36. No hypothesis could pass, whatever
  the data, and since power was adequate, rule 5 labelled clear effects
  ABSENT\_AT\_ADEQUATE\_POWER (invoice testbed: g 0.20, CI [0.15, 0.24], p 0.01, p\_adjusted 0.06).
- **Now:** Under `HOLM`, T5 runs `planner.permutations(spec)` permutations: n\_perm, raised to
  the smallest n with m / (n + 1) ≤ alpha (with verdict.holm's arithmetic), m =
  len(spec.hypotheses). The spec and its hash are unchanged. The number that ran is
  len(NullResult.g\_null). Under `NONE` nothing changes, so RG-06 digests are unaffected.
- **Tests:** `test/test_core_groups.py`: `test_holm_raises_the_permutations_until_alpha_is_reachable`
  and the count check in `test_analysis_runs_on_single_observations`.

---

## C. Test-suite changes (no spec change)

### SC-40 AC-05: two units in two groups

- **Was:** The TwoRate dataset had one unit (one group).
- **Now:** Two units of two positions, u1 in g1 and u2 in g2, each with occupancy counts
  Multinomial(100, (½, ½)) per replicate.
- **Why:** One group gives one fold and empty training sets. T4 cannot run, so rule 1 labels
  the hypothesis NOT\_EVALUATED before rule 2 (NON\_IDENTIFIABLE) is reached. See also SC-10.

### SC-41 Verdict fixture: a consistent Dispersion

- **Was:** `Dispersion(beta=inf, ci=(50, inf), multinomial_compatible=False)`.
- **Now:** `Dispersion(beta=50, ci=(30, 80), multinomial_compatible=False)`.
- **Why:** An upper bound of ∞ means multinomial-compatible by definition, so the old fixture
  contradicted itself. An implementation reading the interval instead of the flag would add
  MULTINOMIAL\_COMPATIBLE to every case and fail V-01.

### SC-42 T-03 also checks the containers

- **Now:** T-03 also asserts that assigning into `ds.counts` and `ds.hypotheses` raises
  TypeError, and so does replacing a per-unit array. Mappings are `FrozenMap` and sequences
  are tuples.
- **Why:** The spec says "assigning to any field raises". The original test only checked the
  arrays.

### SC-43 Small fixes

- `test_power.py`: the docstring's "…" (UTF-8 shown as "â€¦" under cp1252) became "...", and
  every test file is now ASCII.
- References to the deleted `test/README.md` now point here. Its "API choices" list is the
  last section of this log.

### SC-44 `core.models` is a package

- **No spec change.** The interface of `core.models` is unchanged: `from core import models`
  and every public name (`models.GLM`, `models.FitCache`, `models.design_matrix`,
  `models.fisher_information`, `models.newton_solve`, …) work as before.
- **Layout:**

  | Module | Contents |
  |---|---|
  | `models/models.py` | `FittedModel`, `Fixed`, `GLM`, `Mechanistic` and their fits; `model_key`, `FitCache` |
  | `models/utils/layout.py` | `_IdentityLRU`, `Layout`, `layout`, `view_layout`, the layout memo |
  | `models/utils/design.py` | `DesignMatrix`, `design_matrix`, `release_designs`, the design memo, `_RowPattern`, `PAIR_LIMIT` |
  | `models/utils/likelihood.py` | `conditional_logp`, `loglik_binned`, `fisher_information`, `_Terms` |
  | `models/utils/optimization.py` | the GLM's penalised objective, `newton_solve`, `LINE_SEARCH_SLACK`, the convergence check |

  Earlier entries name these as `models.<name>`. The private ones now live at the paths above.
- **Removed:** `penalized_objective(beta, X, seg, y, bin_of, prior_sd)` and its helper
  `_layout_from_bins`. Since the core was first written, nothing (no code, test or spec change)
  has called them: `GLM.fit` builds its objective with `_glm_objective` on the view's layout.
- **Tests:** the two tests that reach private names import them from their module:
  - `test_cr1_multi_categorical.py::test_cr1_05_sparse_gram_equals_pair_gram` uses
    `design._RowPattern` and patches `design.PAIR_LIMIT`;
  - `test_nulls.py::test_n07_permutations_release_their_design_matrices` uses
    `layout._IdentityLRU` and patches `design._DESIGNS`.

### SC-45 Missing feature values (the discovery spec's CR-1)

- **Request:** *Feature discovery interface: specification for TDD* (Nov 15, 2026), 5.4: "the
  core accepts NaN in a feature column, excludes those units from every task that uses that
  feature, and reports the per-task `n_units`." (This CR-1 is the discovery spec's, not the
  data spec's of SC-07.) Its change log is `docs/DISCOVERY_SPEC_CHANGES.md`.
- **Now:**
  - **What is missing.** A unit has no value for a CONTINUOUS feature when the feature is NaN
    at every position of the unit (`Feature.missing`, per unit). Other kinds are never
    missing.
  - **Checks.** `_check_feature` accepts a CONTINUOUS unit that is finite everywhere or NaN
    everywhere; partly NaN is still a violation.
  - **Planner.** Each hypothesis's tasks use the units that have values for the baseline and
    for every component of the hypothesis; the unit groups (`one_group`) are taken on that
    subset, and the task's `n_units` reports it. If no unit has those values, T6 and T11 are
    SKIPPED with `NO_HELD_OUT_GROUP`, as with a single group.
  - Features without missing values give the same plan and results as before.
- **Tests:** `test/test_core_missing.py` (CO-01).

### SC-46 Verdict calibration on a two-sample design (CAL-01, CAL-02)

- **No spec change.** New tests in `test/test_core_calibration.py`, marked `slow`.
- **Why:** Dai, Shen & Pan (arXiv 2103.04985) test feature relevance with the same statistic as
  T4, a held-out loss difference with and without the feature. Near the null that difference
  degenerates, and their normal-approximation test rejects 0.193 at nominal 0.05. T5 instead
  takes p from refits under permutation, which needs no variance estimate. N-06 already shows
  that p is exact on occupancy data with one feature. Nothing checked the T10 label, or a
  two-position unit (where the within-unit permutation is a sign flip) with correlated
  features in the baseline.
- **Now:**
  - **Design.** Two positions per unit (control, treated); six designed sites with reference
    coding, 80 % of units carrying three alternatives and 20 % two; the tested site next to
    the other five, a treated intercept and a continuous covariate in the baseline;
    Dirichlet-multinomial counts (β = 60), three replicates, 400 units.
  - **CAL-01.** Under the null, p ≤ 0.05 and RECOVERABLE each occur in at most 21 of 200
    datasets (exceeded with probability < 10⁻³ at an exact level).
  - **CAL-02.** Positive control: an effect of 1.0 on one alternative is RECOVERABLE in at
    least 16 of 20 datasets, so CAL-01 cannot pass by never rejecting.
  - A fast test checks the premise: the sites are correlated and the design has full rank.
- **Note for adapters:** if every unit carries exactly the same number of alternatives, their
  columns sum to that number times the treated intercept, and the design is rank-deficient
  even with reference coding.

---

## Interface details the tests pin (formerly test/README.md)

- **Enumerated values** are upper-case strings exactly as in the spec ("INDEPENDENT",
  "BINARY", "RAN", "SKIPPED", "TRUE", "NA", "RECOVERABLE", …).
- **Exceptions** all live in `core.types`: `InvalidDataset` (with `.violations`),
  `InvalidSpec`, `MissingFeature`, `PseudoReplicate`, `TooFewReplicates`, `NoCrossPair`.
- **`ReplicatedCounts`** takes the spec's fields as keyword arguments. It also offers
  `n_independent`, `independent`, `has_strata`, `has_hypotheses`, `content_hash`,
  `to_bytes()` and `from_bytes()`. `Feature(kind, values, levels=None, k=None)`.
- **`Design(R, N=None, m=None)`** (SC-14).
- **Intermediate shapes:**
  - `BinMap` has `.bin_of[unit]`, `.widths[unit]` and `.w`.
  - `FoldAssignment` has `.fold_of[group]` and `.n_folds`.
  - `View` has `.replicate` and `.unit_ids`.
  - `FittedModel.logprob(view)` returns `(ll, n)`, mappings keyed by unit id.
  - `FitCache` has `.hits` and `.misses`.
- **Dispersion:**
  - `PairCounts` has `.unit`, `.replicate_a`, `.replicate_b`, `.y1`, `.y2`.
  - `collect_pairs(..., replicates=None)` takes the replicates to pair (the spec's "a pseudo
    replicate is requested").
- **Transfer:**
  - `pairs` returns `(train, test)` tuples.
  - `UnitGain` has `.pair`, `.unit`, `.fold`, `.gain`, `.reads`.
  - `consistency(cross_pair_g_rw_values)` (SC-06).
- **Nulls:** `permutation_groups(ds, None)` means stratum NONE.
- **Forecast:** `power_from(dist, alpha)` returns `(c, power)`. `information(p, h, Z, N)` takes
  `Z = None` for no baseline columns.
- **Resolution:**
  - `residuals` takes and returns mappings keyed by unit.
  - `ResolutionResult.effective_width[fraction]` is `None` for NONE.
  - A curve is a sequence of `(w, r, ci_lo, ci_hi)`.
- **Identifiability:** `analyse(model, theta, N, channels, candidates, contrasts, se_max)` with
  `contrasts` a dict. `IdentifiabilityResult.ranking` holds channel names.
- **Planner:**
  - Nodes and outcomes are keyed `(task, hypothesis)`, with hypothesis `None` for T1, T2, T3
    and T8.
  - `Plan` is a dataclass with `.nodes` (topological order), `.edges` (`(dependency,
    dependant)`) and `.pre`.
  - Precondition entries have `.action` and `.reason`.
- **Verdict:** `Verdict.evidence` is a mapping (AC-04 reads `evidence["beta"]`). A hypothesis
  maps to an `IdentifiabilityResult` entry by name (`contrast_se[h]`).
- **V-01 case a:** whether modifiers may attach to NOT\_EVALUATED is left open, so only the
  label and reason are asserted. The implementation computes them as for any label (SC-29).
- **TR-04:** the printed G\_rw (−0.065368730) is the rounded closed form
  (8 ln 3 − 14 ln 2)/14. The test checks the closed form to 1e-12 and the printed value to its
  9 decimals.
