# Study Spec: Calibrated Verdicts as Decision Gates in ML Model Selection

Dec 8, 2026 · @ololl

**Revision 2 (Dec 8, 2026), before lock.** Changes after implementation and review: V1–V3 use one A/A pair per D1 configuration and a block-bootstrap interval (sections 3, 7.4, 7.8); V4 drops the exact-linear-combination row, which G-6 covers; failed decisions leave the error denominators (5.6); an all-dropped configuration is fitted as the feature-free baseline (4.6, 7.4); κ is iterated in the pilot (8.1); T3 and T4 get a download smoke run before the pilot (8.1); the smoke stage lists T1, T2 and T4 explicitly and a missing dataset is an error (8.1); injection keeps only the unit's rows (7.3); the config loader reads the task key `null` although YAML parses the unquoted key as the null value (12.1); and the interpretations recorded during implementation are written into the sections they belong to (5.2, 5.5, 7.4, 7.6, 7.7, 8.5, 9.1, 12.3). Python ≥ 3.12 (6.2).

## 1. Summary and scope

The study tests one claim: gating ML selection decisions on the framework's three-label verdict, with evidence added only where the verdict says UNDERPOWERED, makes fewer wrong decisions than current practice at the same average compute.

It runs as a separate package, `gatestudy`, in `studies/gate_study/`. It imports the framework through one module and changes nothing under `src/`. Removing or extracting the folder leaves the framework untouched.

**In scope**

- Single keep, drop and add decisions on model components, scored against oracle ground truth (loop D1).
- Parallel ablation of all components at once, with Fisher-based redundancy grouping (loop D2).
- Champion–challenger hyperparameter selection, scored by regret (loop D3).
- Compute spent per decision, counted in training seeds.
- Calibration of the closed-form power forecast that drives the verdict.
- One exploratory check of `evalcore`'s unit-of-independence assumption when the runs are model refits.

**Out of scope**

- Fisher-preconditioned or score-function search gradients. This study validates the acceptance rule such an optimizer would need; the optimizer itself is a later study.
- Decisions about individual network weights.
- LLM or prompt pipelines.
- Any edit to `src/`, its tests or its configuration.

## 2. Background and decision model

Every decision in the study compares two trained configurations: X, the richer or challenging one, and Y, the simpler or incumbent one. The true effect is the expected loss of Y minus that of X, so a positive value means X is better. This follows `core.transfer`: gain is candidate minus baseline.

```latex
\mu = U(Y) - U(X), \qquad U(c) = \mathbb{E}_{\text{seed}}\big[\,\mathbb{E}_{i \sim \text{population}}\, \ell_{c,i}\,\big]
```

U(c) is conditional on the replicate's training set and marginal over training seeds. Per-example loss is log-loss for classification and squared error for regression.

**Indifference zone.** A decision is scored only when the truth is clear, following the indifference-zone formulation of ranking and selection. With a smallest meaningful effect δ\* > 0:

| True effect | Correct choice | Error if the other is chosen |
| --- | --- | --- |
| μ ≥ δ\* | X | missed gain (a "wrong drop" when X was the incumbent) |
| μ ≤ 0 | Y | retained null (a "false accept" when Y was the incumbent) |
| 0 < μ < δ\* | either | none; counted, excluded from error denominators |

**Where the third label can matter.** A rule that picks X only on a significant one-sided test (SIG) never uses the distinction between ABSENT\_AT\_ADEQUATE\_POWER and UNDERPOWERED. The verdict differs from SIG in exactly three places, and the design targets them:

1. When X is the incumbent (drop decisions), UNDERPOWERED keeps X, while SIG drops it.
2. Sequential allocation adds seeds only to UNDERPOWERED decisions.
3. In parallel ablation, NON\_IDENTIFIABLE groups components before they are tested.

When Y is the incumbent (add decisions, and every hyperparameter challenger), the fixed-budget verdict chooses exactly as SIG does. The study states this equivalence and does not count it as a result.

**Framework modules reused.** All are public names, imported only through `gatestudy/framework.py`.

| Module and names | What it provides | Used for |
| --- | --- | --- |
| `core.rng`: `derive`, `derive_seed` | keyed, order-independent generators | every random draw and training seed |
| `core.numerics`: `percentile_interval` | order-statistic percentile interval | bootstrap intervals |
| `core.power`: `wilson` | 95 % Wilson interval for k of n | G-3 (the validity criteria use a block bootstrap, section 3) |
| `core.identifiability`: `spectrum`, `contrast_se`, `contrast_status`, `TOL` | Fisher null directions, contrast standard errors, status labels | redundancy detection in D2 |
| `core.types`: `Verdict`, `FrozenMap` | the verdict record | gate output |
| `evalcore.verdict`: `comparison` | first-match label rules for a two-version comparison | gate labels |
| `evalcore.types`: `EvalSpec`, `EvalData` | alpha and power target carrier; case-run records | gate configuration; exploratory X3 |
| `evalcore.stats`: `holm` | NaN-aware Holm adjustment | D2 test families |
| `evalcore.compare`: `evidence` | case-paired sign-flip comparison | exploratory X3 |

`evalcore.verdict.comparison` reads only `alpha` and `power_target` from its `EvalSpec`. The study therefore builds an `EvalSpec` with those two fields set and leaves `delta_star` at its default. The study's own δ\* lives in its configuration, in loss units.

## 3. Research questions and hypotheses

One primary hypothesis, four key secondaries behind it, five validity criteria and seven exploratory analyses. Everything here is frozen in `PREREGISTRATION.md` before the main stage runs (section 8).

**Research questions**

1. Does verdict gating with sequential allocation make fewer wrong selection decisions than averaging seeds at the same compute?
2. How much compute does sequential allocation save against a fixed maximal budget?
3. Does Fisher-based redundancy grouping prevent harmful joint drops in parallel ablation?
4. Does the gate improve end-to-end hyperparameter selection?
5. Are the verdict's labels calibrated: false accepts near α, wrong drops near 1 − power target, forecast power near realized power?

**Primary and key secondary hypotheses.** S̄ is the compute-matched budget: the mean number of seeds per decision that VERDICT\_SEQ used, rounded up. In D3 it is the number of distinct (configuration, seed) pairs VERDICT\_SEQ read, divided by K and rounded up.

| ID | Loop | Hypothesis | Endpoint | Test |
| --- | --- | --- | --- | --- |
| H1 (primary) | D1 | VERDICT\_SEQ has a lower total decision error rate than NAIVE@S̄ | total error rate outside the indifference zone | two-sided paired sign-flip over (task, replicate) blocks, α = 0.05 |
| H2 | D1 | VERDICT\_SEQ has a lower total error rate than SIG@S̄ | same | same |
| H3 | D1 | VERDICT\_SEQ is non-inferior to VERDICT@20 in total error (margin 0.02) and uses at most 12 seeds per decision on average | error difference; mean seeds | intersection–union: p = max of two one-sided sign-flip tests |
| H4 | D2 | VERDICT has a lower joint-drop error rate than VERDICT\_NOID | joint-drop error per unit | two-sided paired sign-flip |
| H5 | D3 | VERDICT\_SEQ has lower regret than NAIVE@S̄ | regret of the selected configuration | two-sided paired sign-flip |

H2–H5 are tested only if H1 is rejected, then with Holm at 0.05 across the four (fixed-sequence gatekeeping).

**Validity criteria.** These are pass/fail checks with exact ground truth, not members of the test family. A/A pairs of one (task, replicate) share the data and the validation shards, so they are not independent. V1 and V2 are therefore judged by the upper end of a 95 % block-bootstrap interval: (task, replicate) blocks are resampled within task strata, and the statistic is the pooled ratio of choices to pairs. V1 and V2 are judged pooled over the seeded cells (M2 and M3 of every task, 8 cells); per-cell rates are reported, not judged.

| ID | Check | Construction | Pass if |
| --- | --- | --- | --- |
| V1 | false accepts at μ = 0 | A/A pairs: one per D1 configuration c of a unit (full, and full minus each component). Y is c's decision stream 0–19 on shards V₀…V₁₉. X is the full configuration's A/A stream 200–219, and for every other c its oracle stream, oracle seed 100 + s scored on shard Vₛ. Both streams fit the same training rows, so μ = 0 exactly. 1 + p pairs per unit: 20 in T1 and T2, 22 in T3, 16 in T4; 4,680 pooled at R = 30 | P(choose X) upper bound ≤ α + 0.025 for SIG@5, VERDICT@5, VERDICT@20 and VERDICT\_SEQ |
| V2 | wrong drops at μ = δ\* | shifted A/A: δ\* added to every per-example loss of Y | VERDICT@5 and VERDICT\_SEQ: P(choose Y) upper bound ≤ (1 − power target) + 0.05 = 0.25. NI@5: ≤ α + 0.025 |
| V3 | power forecast calibration | shifted A/A at μ = k·δ\*, k ∈ {0.5, 1, 1.5, 2}, at S ∈ {5, 10, 20}, VERDICT@S with Y the incumbent | \|mean forecast power − observed rate of RECOVERABLE\| ≤ 0.10 in every (cell, k, S), by the point estimate. The forecast is the power at the true effect k·δ\*, at the test's α and the seeds read, so both sides describe detection at the same effect and level. The observed rate's block-bootstrap interval is reported |
| V4 | identifiability truths | exact copy, ρ = 0.999 copy, independent nulls | exact copy NON\_IDENTIFIABLE in 100 % of units; ρ = 0.999 not IDENTIFIED in ≥ 95 %; independent nulls IDENTIFIED in 100 % |
| V5 | oracle precision | oracle standard error of μ | SE(μ) ≤ δ\*/4 for ≥ 95 % of D1 decisions in the cell |

Tolerance 0.10 in V3 matches `TAU` in `analysis/planning/calibrate.py`. An exact linear combination is linear algebra, not something the data can vary, so it is checked by G-6 only; injecting one would add a component and change D1 and D2. M1 (deterministic linear models) is excluded from V1–V3, because an A/A pair there has zero variance by construction. A cell that fails V5 is reported as exploratory only. If VERDICT\_SEQ fails V1 or V2, H1 is still tested, and the report states that the labels are miscalibrated.

The V2 bound follows from the verdict's rules. ABSENT needs p > α and forecast power at δ\* ≥ power target. If the forecast is accurate, P(p > α at μ = δ\*) ≤ 1 − power target. Sequential looks and plug-in variance can loosen this, which is why V2 tests it rather than assumes it.

**Exploratory analyses** (no confirmatory claims)

| ID | Question |
| --- | --- |
| X1 | VERDICT@5 against NI@5 on drop decisions: both error types and operating-characteristic curves, P(choose X) against μ/δ\* |
| X2 | Optimism in D3 (true loss minus reported validation loss). Gating on significance is expected not to remove it, because significance filters exaggerate the estimates they pass |
| X3 | `evalcore.compare.evidence` on accuracy, with validation examples as cases and seeds as runs: A/A false-accept rate per family. Expected above α where seed variance is large, because a seed shifts every case in its shard together |
| X4 | δ\* sensitivity at 0.5× and 2× |
| X5 | Asymmetric error costs: a choice of Y with μ ≥ δ\* (a wrong drop or a missed gain) weighted 2 and 0.5 against a retained null |
| X6 | Redundancy dose response in D2: ρ ∈ {0.95, 0.999, exact} |
| X7 | UNDERPOWERED rate against S, by cell |

## 4. Study design

The design is a replay. Every configuration a decision might read is trained once with 20 decision seeds and 20 oracle seeds, and every arm reads prefixes of the same cache. Arms are therefore compared on identical evidence, and fixed-budget arms at any seed count cost nothing extra.

### 4.1 Tasks

| ID | Source | Target and loss | Train | Validation shards | Audit set | Components |
| --- | --- | --- | --- | --- | --- | --- |
| T1 | synthetic DGP | binary, log-loss | 10,000 | 20 × 2,000 | 200,000 fresh | 19: 6 strong, 4 weak, 6 null, 3 redundant |
| T2 | synthetic DGP | continuous, squared error | 10,000 | 20 × 2,000 | 200,000 fresh | 19, as T1 |
| T3 | `sklearn.datasets.fetch_covtype` (581,012 rows, 54 columns, 7 classes) | 7-class, log-loss | 20,000 | 20 × 2,000 | 200,000 from the remainder | 21: 10 numeric, wilderness group, soil group, 6 null, 3 redundant |
| T4 | `sklearn.datasets.fetch_california_housing` (20,640 rows, 8 features) | continuous, squared error | 5,000 | 20 × 300 | the remaining 9,640 | 15: 8 native, 4 null, 3 redundant |

**Synthetic DGP (T1, T2).** Base features z₁…z₁₆ are independent standard normals. The linear predictor is η = Σ βⱼ zⱼ + 0.5·z₄z₅, with β = 1 for z₁–z₆ (strong), β = κ·(0.5, 1, 1.5, 2) for z₇–z₁₀ (weak) and β = 0 for z₁₁–z₁₆ (null).

- T1: y \~ Bernoulli(σ(η)).
- T2: y = η + ε, ε \~ N(0, Var η), so the true function explains half the variance. Var η = Σβ² + 0.25, since the product of two independent standard normals has unit variance and is uncorrelated with each z.
- κ is set in the pilot so that the median oracle effect of z₈ (β = κ) under M2 equals δ\*. It is iterated in the pilot (section 8.1) and frozen at lock. The weak features then span roughly 0.25δ\* to 4δ\* in effect, covering both edges of the indifference zone.

**Injected components (all tasks).** These give exact ground truth for redundancy and irrelevance:

- Redundant: r₁ is an exact copy of one strong or native column. r₂ = 0.999·x̃ + √(1 − 0.999²)·e and r₃ = 0.95·x̃ + √(1 − 0.95²)·e, where x̃ is another standardized column and e an independent standard normal. In T1 and T2 the sources are z₁, z₂ and z₃.
- Null (T3, T4): copies of randomly chosen native numeric columns, permuted over all rows once per replicate. They keep their marginal distribution and are independent of the target.
- Which columns are copied or permuted is drawn with `derive(root, "inject", task, stage, r)`.

**Component definition.** A component is one column, except in T3. There the 4 wilderness dummies form one component and the 40 soil dummies form another. Ablating a component removes all its columns.

### 4.2 Model families

| ID | Classifier · regressor | Fixed settings | Source of seed variance |
| --- | --- | --- | --- |
| M1 | `LogisticRegression` · `Ridge`, after `StandardScaler` | C = 1.0, max\_iter = 1000 · alpha = 1.0 | none (deterministic) |
| M2 | `HistGradientBoostingClassifier` · `HistGradientBoostingRegressor` | max\_iter = 500, early\_stopping = True, validation\_fraction = 0.1, n\_iter\_no\_change = 20 | the internal early-stopping split |
| M3 | `MLPClassifier` · `MLPRegressor`, after `StandardScaler`; regression target standardized with `TransformedTargetRegressor` | hidden\_layer\_sizes = (128, 64), alpha = 1e-4, learning\_rate\_init = 1e-3, batch\_size = 256, max\_iter = 200, early\_stopping = True, validation\_fraction = 0.1, n\_iter\_no\_change = 10 | initialization, shuffling, early-stopping split |

Every fit sets `random_state` to the seed for that index. Scalers are fitted on the training set only. Losses are always computed on the original target scale.

### 4.3 Splits, seeds and units

- A unit is one (task, family, replicate). Its train, shard and audit sets are disjoint, drawn with `derive(root, "split", task, stage, r)`. Synthetic data are generated fresh per replicate with `derive(root, "data", task, stage, r)`.
- Decision seed s ∈ 0…19 uses validation shard Vₛ. Both configurations of a pair are scored on the same shard (a paired design), and every seed has its own shard, so seed-to-seed spread includes example sampling.
- Training seeds depend on (task, stage, replicate, seed index), never on the configuration. Pairs therefore share common random numbers.
- Seed streams: decision 0–19, oracle 100–119, A/A second stream 200–219.
- Replicates: pilot R = 5, main R = 30 per cell. D1 and D2 run in 12 cells (4 tasks × 3 families), giving 360 main units. D3 runs in 8 cells (M2 and M3), giving 240 units.
- δ\* for each (task, family) is 0.01 × the median over pilot units of U(full configuration), frozen at lock.

### 4.4 Decision loops

**D1, single decisions.** For each component j, X = full configuration and Y = full minus j. Each pair yields two decision records:

- ADD: the incumbent is Y (should j be added?).
- DROP: the incumbent is X (can j be removed?).

The two records share evidence and truth and differ only in which configuration the verdict keeps under UNDERPOWERED. D1 does not apply rule 0 (section 5.2); grouping is limited to D2.

**D2, parallel ablation.** Each arm decides DROP for every component of the unit at once, at S = 5, and removes everything it judged droppable. Test-based arms adjust p across the unit's tests with Holm, computing power at α/m (the `evalcore.run._alpha` convention). VERDICT additionally forms identifiability groups (section 7.6) and tests each linked group whole, as X = full and Y = full minus the group. If a group's verdict is ABSENT, the whole group goes; otherwise it stays whole. The final model's true loss is then measured by the oracle.

**D3, hyperparameter selection (M2, M3).** K = 16 candidates on the full feature set are sampled per unit from the space in section 12 with `derive(root, "hpo", task, family, stage, r)` and put in random order. The first candidate is the initial incumbent. Each later candidate is X and challenges the incumbent Y. The final incumbent is the selection.

### 4.5 Arms

ḡ is the mean of the per-seed gains gₛ over the S seeds read, and σ̂ their standard deviation (section 5.1).

| Arm | Seeds read | Chooses X when | Otherwise | Loops |
| --- | --- | --- | --- | --- |
| NAIVE@S | S ∈ {1, 5, S̄, 20} | ḡ > 0 | Y | D1, D2 (S = 5), D3 (S ∈ {1, S̄, 20}) |
| ONE\_SE@5 | 5 | ḡ > σ̂/√S | Y | D1, D2 |
| SIG@S | S ∈ {5, S̄} | one-sided p ≤ α | Y | D1, D2 (Holm), D3 (S = 5) |
| NI@5 | 5 | upper confidence bound UCB₁₋α(μ) ≥ δ\* | Y, when UCB < δ\* | D1, D2 (Holm on non-inferiority p) |
| VERDICT@S | S ∈ {5, 20} | RECOVERABLE | Y if ABSENT\_AT\_ADEQUATE\_POWER; the incumbent if UNDERPOWERED | D1 |
| VERDICT\_SEQ | looks at 5, 10, 15, 20 | RECOVERABLE at a look | Y if ABSENT at a look; the incumbent after a futility stop or the last look | D1, D3 |
| VERDICT\_NOID@5 | 5 | VERDICT@5 with Holm, no grouping | as VERDICT@5 | D2 |
| VERDICT@5 (grouped) | 5 | VERDICT\_NOID with identifiability groups tested whole | as VERDICT@5 | D2 |

In D3 the incumbent is always Y, so VERDICT@5 chooses exactly as SIG@5 there and is not run separately.

### 4.6 Ground truth and endpoints

**Oracle.** Every configuration an endpoint needs is trained on the unit's training set with the 20 oracle seeds and scored on the audit set. u\_{c,s} is the mean audit loss of configuration c under seed s, and U(c) is the mean of u\_{c,s} over the oracle seeds.

- μ = U(Y) − U(X).
- SE(μ)² = SE\_seed² + SE\_audit². SE\_seed is the standard deviation over oracle seeds of u\_{Y,s} − u\_{X,s}, divided by √20. SE\_audit is the standard deviation over audit examples of the seed-averaged per-example difference, divided by √(audit size).
- A decision is oracle-ambiguous when its μ lies within 2·SE(μ) of 0 or of δ\*. The primary analysis uses the point estimate. A sensitivity analysis drops ambiguous decisions.

**Endpoints**

| ID | Endpoint | Definition |
| --- | --- | --- |
| E1 | decision error | 1 if the arm chose X with μ ≤ 0 or Y with μ ≥ δ\*; undefined in the zone and for NOT\_EVALUATED decisions (section 5.6) |
| E2 | compute | D1: seeds read per decision. D3: distinct (configuration, seed) pairs read |
| E3 | joint-drop error | D2: 1 if U(final) − U(full) ≥ δ\*. A final configuration with every component dropped is fitted as the feature-free baseline (section 7.4), so E3 is defined for it |
| E4 | regret | D3: U(selected) − min over the K candidates of U |
| E5 | optimism | D3: U(selected) minus the selected configuration's mean validation loss over the seeds the arm read |
| E6 | forecast and detection | V3: forecast power and the observed rate of RECOVERABLE |
| E7 | identifiability status | per column and per component; V4 and X6 |

## 5. Statistical analysis plan

Decisions use a one-sided paired t-test over seeds with noncentral-t power. The study's own comparisons use paired sign-flip tests over independent (task, replicate) blocks, with stratified cluster bootstrap intervals.

### 5.1 The decision statistic

For a pair (X, Y) and decision seed s, the gain on shard Vₛ of size nᵥ is:

```latex
g_s = \frac{1}{n_v} \sum_{i \in V_s} \left( \ell_{Y,s,i} - \ell_{X,s,i} \right), \qquad \bar g = \frac{1}{S} \sum_{s=1}^{S} g_s, \qquad \hat\sigma^2 = \frac{1}{S-1} \sum_{s=1}^{S} (g_s - \bar g)^2
```

The test of H₀: μ ≤ 0 against μ > 0 is the one-sided t-test, the same as `scipy.stats.ttest_1samp(g, 0, alternative="greater")`:

```latex
t = \frac{\bar g \sqrt{S}}{\hat\sigma}, \qquad p = 1 - F_{t,\,S-1}(t)
```

Forecast power at effect δ and level α′ is the noncentral-t power, computed with `scipy.stats.nct`:

```latex
\operatorname{power}(\delta; S, \hat\sigma, \alpha') = 1 - F_{\mathrm{nct}}\!\left(t_{1-\alpha',\,S-1};\ S-1,\ \delta\sqrt{S}/\hat\sigma\right)
```

The non-inferiority rule (NI) uses the upper confidence bound UCB = ḡ + t₁₋α,ₛ₋₁·σ̂/√S. Its p-value for H₀: μ ≥ δ\* is F\_{t,S−1}((ḡ − δ\*)√S/σ̂), and p\_NI ≤ α exactly when UCB ≤ δ\*.

**Edge cases**

- S < 2: no test. Only NAIVE@1 reads a single seed.
- σ̂ = 0: p = 0 if ḡ > 0, else 1. Power = 1 for every δ > 0. UCB = ḡ.
- Non-finite losses: the decision is NOT\_EVALUATED for every arm (section 5.6).

**Sensitivity statistic.** The exact one-sided sign-flip p-value over seeds, with all 2^S sign vectors enumerated:

```latex
p_{\text{flip}} = 2^{-S} \sum_{\varepsilon \in \{\pm 1\}^S} \mathbf{1}\!\left[\tfrac{1}{S}\textstyle\sum_s \varepsilon_s g_s \ge \bar g\right]
```

Its smallest possible value is 2^−S, which is 0.031 at S = 5. That is why it is the sensitivity analysis and the t-test is primary.

### 5.2 Verdict labels

The gate builds the evidence {status, delta = ḡ, p, power = power(δ\*; S, σ̂, α\_eff)} and passes it to `evalcore.verdict.comparison` with `EvalSpec(alpha=α_test, power_target=0.8)`. The first matching rule gives the label:

1. status other than EVALUATED: NOT\_EVALUATED.
2. p (or the Holm-adjusted p) ≤ α\_test: RECOVERABLE. Its modifier is IMPROVEMENT, since a one-sided p ≤ α forces ḡ > 0.
3. power ≥ 0.8: ABSENT\_AT\_ADEQUATE\_POWER.
4. Otherwise: UNDERPOWERED.

Where a component's columns are linked to another component's (section 7.6), a rule 0 before these returns NON\_IDENTIFIABLE. Rule 0 applies in D2 only. NON\_IDENTIFIABLE keeps the incumbent.

| Setting | α\_test (compared with p) | α\_eff (used for power) |
| --- | --- | --- |
| single decision, fixed S | α | α |
| D2 family of m tests | α, compared with Holm-adjusted p | α/m, with m the number of evaluated tests (NaN p values do not count, as in `evalcore.stats.holm`) |
| VERDICT\_SEQ, 4 looks | α/4 = 0.0125, raw p | α/4 |

### 5.3 Sequential rule (VERDICT\_SEQ)

Looks happen at S = 5, 10, 15, 20, reading seeds 0 to S − 1. At each look:

1. If p ≤ 0.0125: RECOVERABLE. Stop and choose X.
2. Else if power(δ\*; S, σ̂, 0.0125) ≥ 0.8: ABSENT. Stop and choose Y.
3. Else if power(δ\*; 20, σ̂, 0.0125) < 0.4: futility. Stop as UNDERPOWERED and keep the incumbent.
4. Else if S < 20: go to the next look.
5. Else: UNDERPOWERED. Keep the incumbent.

Bonferroni over the four looks bounds P(any RECOVERABLE | μ ≤ 0) by α. No such bound is claimed for wrong ABSENT across looks; V2 measures it.

### 5.4 Comparing arms

**Independent block.** All three families of a (task, replicate) share the same data draw, so the independent unit of inference is the block (task, replicate). The main stage has 4 × 30 = 120 blocks. Per-family records are summed within their block.

**Matched budget.** S̄ is computed per cell (task, family). In D1 it is ⌈mean seeds per decision of VERDICT\_SEQ⌉ in that cell. In D3 it is ⌈distinct (configuration, seed) pairs read by VERDICT\_SEQ ÷ 16⌉. Fixed-budget arms at S̄ are replayed from the cache.

**H1 and H2.** For arms a and b, block u holds nᵤ decisions outside the zone (the same for both arms, because the zone comes from the oracle) and eᵤ(a), eᵤ(b) errors.

```latex
\hat\Delta = \frac{\sum_u \big(e_u(a) - e_u(b)\big)}{\sum_u n_u}, \qquad T = \sum_u d_u,\quad d_u = e_u(a) - e_u(b)
```

The p-value comes from 10,000 random sign flips of the dᵤ, drawn with `derive(root, "flip", hypothesis_id)`: p = (1 + #{|T\*| ≥ |T|}) / 10,001. The 95 % interval for Δ̂ is a cluster bootstrap over blocks, stratified by task, with 10,000 resamples and `core.numerics.percentile_interval`.

**H3**, an intersection–union test with p\_H3 = max(p\_a, p\_b):

- (a) Error non-inferiority. dᵤ = eᵤ(VERDICT\_SEQ) − eᵤ(VERDICT@20) − 0.02·nᵤ. One-sided sign-flip: p\_a = (1 + #{T\* ≤ T}) / 10,001.
- (b) Compute. cᵤ = seeds read by VERDICT\_SEQ − 12·kᵤ, where kᵤ counts all D1 decisions in the block. One-sided sign-flip in the same way.

Flipping signs around a non-zero margin assumes that dᵤ is symmetric at the boundary. The report shows the bootstrap interval alongside, and the two must agree in direction.

**H4.** dᵤ sums, over the block's families, E3(VERDICT grouped) − E3(VERDICT\_NOID). Two-sided sign-flip.

**H5.** dᵤ sums, over M2 and M3, (regret of VERDICT\_SEQ − regret of NAIVE@S̄) ÷ δ\* for that cell. Normalizing makes tasks and families comparable. Two-sided sign-flip.

### 5.5 Multiplicity

- H1 is tested at 0.05.
- If H1 is rejected, H2–H5 are tested with Holm at 0.05 (`evalcore.stats.holm`). If not, they are reported descriptively.
- V1–V5 are pass/fail criteria, not tests.
- Exploratory analyses report estimates and intervals only.

### 5.6 Failures and missing data

- A fit that raises, or produces a non-finite loss, marks its (configuration, seed) FAILED. Every decision that reads it is NOT\_EVALUATED for every arm, so all arms lose the same decisions. A decision counts as reading every decision seed 0–19 of X and Y, also for arms that read fewer.
- A NOT\_EVALUATED decision keeps the incumbent as an action, but it is excluded from the numerator and the denominator of every error rate (E1). It is not scored as the incumbent's choice, so a failed fit never counts as a missed gain or a retained null.
- Failure counts are reported by cell. A cell with more than 2 % of its decisions failed is flagged.
- `ConvergenceWarning`s are counted and reported. They are not failures.

### 5.7 Sensitivity analyses

- Oracle-ambiguous decisions excluded.
- Gate rerun with p\_flip in place of the t-test p.
- ADD and DROP records analysed separately.
- Per-cell estimates for H1–H5.
- X4 (δ\* scaled) and X5 (unequal error costs).

### 5.8 Study power

The pilot estimates the block-level variance of dᵤ for H1 and projects the standard error of Δ̂ at R blocks per task. The main stage needs a projected SE ≤ 0.01. If R = 30 falls short, R is raised, to at most 50, before lock.

### 5.9 Reporting

The report shows every arm and every cell, whatever the outcome. It includes:

1. An operating-characteristic curve per arm: P(choose X) against μ/δ\*.
2. An error–compute frontier: fixed arms at S = 2…20 as curves, VERDICT\_SEQ as a point.
3. Pass/fail tables for V1–V5.
4. H1–H5 estimates with intervals and p-values.
5. Tables for D2 and D3, and the exploratory results.

## 6. Repository layout and isolation

The study lives entirely in `studies/gate_study/` at the repository root. It is an installable package with its own tests, configuration and ignored outputs, and it reaches the framework through a single module.

```text
<repo>/
├── src/                              framework, unchanged
└── studies/
    └── gate_study/
        ├── README.md
        ├── PREREGISTRATION.md        written at lock (section 8)
        ├── pyproject.toml            package gatestudy and its dependencies
        ├── .gitignore                ignores cache/ and results/
        ├── configs/
        │   ├── smoke.yaml
        │   ├── pilot.yaml
        │   └── main.yaml
        ├── src/gatestudy/
        │   ├── __init__.py           __version__
        │   ├── framework.py          the only module that imports core or evalcore
        │   ├── types.py
        │   ├── config.py
        │   ├── provenance.py
        │   ├── tasks/
        │   │   ├── __init__.py
        │   │   ├── synthetic.py      T1, T2
        │   │   ├── realdata.py       T3, T4
        │   │   ├── inject.py         null and redundant components
        │   │   └── registry.py
        │   ├── splits.py
        │   ├── models.py
        │   ├── cache.py
        │   ├── train.py
        │   ├── oracle.py
        │   ├── stats.py
        │   ├── identify.py
        │   ├── gate.py
        │   ├── rules.py
        │   ├── loops/
        │   │   ├── __init__.py
        │   │   ├── single.py         D1
        │   │   ├── parallel.py       D2
        │   │   └── select.py         D3
        │   ├── aa.py                 A/A constructions for V1–V3
        │   ├── endpoints.py
        │   ├── analysis.py
        │   ├── checks.py             acceptance gates G-1 to G-8
        │   └── run.py                command line
        ├── tests/
        │   ├── conftest.py
        │   ├── golden/               smoke outputs for the extraction check
        │   └── test_*.py
        ├── cache/                    ignored: per-example losses
        └── results/                  ignored: TSV and JSON outputs
```

### 6.1 Isolation rules

1. No file outside `studies/gate_study/` is created or changed. The study's own `.gitignore` covers its outputs.
2. Only `gatestudy/framework.py` imports framework code, and only from `core` and `evalcore`. It never imports `data`, `service`, `storage`, `sources`, `model` or `analysis`, which pull in database, web-service and path-manipulating code the study does not need.
3. Only public names are imported: no name that starts with an underscore.
4. Imports are top-level (`import core`, `from evalcore import ...`), the convention of `evalcore` and `analysis/planning/calibrate.py`. The `src.`-prefixed style of the older recoverability scripts is not used.
5. The framework never imports `gatestudy`.
6. Study tests run on their own with `pytest studies/gate_study/tests`. Nothing is added to the root test configuration.
7. The pilot and main stages refuse to start if `git status --porcelain -- src` is not empty. The framework commit is recorded in every provenance file.

Rule 2 is enforced by `tests/test_boundary.py`, which parses every module's AST.

### 6.2 Making the framework importable

The framework imports as top-level `core` and `evalcore`, so `src` must be on the import path. Two setups are supported. Which one the repository uses is open point O-1.

- **Path:** `PYTHONPATH=src:studies/gate_study/src` on Linux and macOS. In PowerShell it is `$env:PYTHONPATH = "src;studies\gate_study\src"`, because Windows separates paths with `;`.
- **Editable installs:** `pip install -e .` for the framework, if it is installable, and `pip install -e studies/gate_study`.

If the import fails, `framework.py` raises an `ImportError` that names both setups.

`pyproject.toml` declares Python ≥ 3.12, matching the framework's own `pyproject.toml`. Dependencies are `numpy`, `scipy`, `scikit-learn` ≥ 1.4 (the exact version is pinned at lock) and `pyyaml`. Tests also need `pytest`.

### 6.3 Extraction to an independent repository

1. Copy `studies/gate_study/` into a new repository as its root.
2. Add the framework as a dependency, pinned to the commit recorded in the main stage's provenance, by git URL or as a built distribution.
3. Edit `framework.py` only if module paths differ in that dependency. No other module may need changes. Rule 2 guarantees that.
4. Run the whole test suite, including the pin tests (G-7) and the determinism check against `tests/golden/` (G-2). Outputs must be byte-identical.
5. Delete `studies/gate_study/` from the framework repository.

## 7. Implementation specification

The package follows the framework's conventions:

- Immutable records: frozen dataclasses, read-only arrays, `FrozenMap`.
- Upper-case string enums.
- Every random draw from `derive(root, *keys)`.
- Validation that collects every problem before raising.

Training is separated from deciding. `train` fills a content-addressed cache. `decide` and `analyse` only read it, so all arms see identical evidence and any stage can be rerun alone.

&#91;embedded content: study pipeline · 9 stages\]

Stages 1–3 run once, in `train`. Stages 4–9 only read the cache, so every arm is judged on the same seeds, and a fixed-budget arm at any seed count costs nothing extra.

### 7.1 `framework.py`, the single import point

```python
"""The only module that imports the framework (isolation rule 2)."""
try:
    import core
    import evalcore
except ImportError as err:
    raise ImportError(
        "gatestudy needs the framework packages core and evalcore: put <repo>/src on "
        "PYTHONPATH, or pip install -e the framework") from err

from core import __version__ as CORE_VERSION
from core.identifiability import TOL, contrast_se, contrast_status, spectrum
from core.numerics import percentile_interval
from core.power import wilson
from core.rng import derive, derive_seed
from core.types import FrozenMap, Verdict
from evalcore import __version__ as EVALCORE_VERSION
from evalcore.compare import evidence as case_paired_evidence
from evalcore.stats import holm
from evalcore.types import OVERALL, EvalData, EvalSpec
from evalcore.verdict import comparison as comparison_verdict
```

At the time of writing, `core.__version__` is "0.1.0" and `evalcore.__version__` is "0.2.0". The study records these versions and does not assert them. Pin tests (G-7) catch changes in behaviour.

### 7.2 Records (`types.py`)

| Record | Fields | Notes |
| --- | --- | --- |
| `UnitKey` | task, family, stage, replicate | stage is SMOKE, PILOT or MAIN |
| `Config` | family, params (`FrozenMap`), dropped (frozenset of component names) | `digest` = sha256 of canonical JSON. NaN is written "NaN", keys are sorted |
| `Decision` | unit, loop (D1, D2, D3), decision\_id, kind (ADD, DROP, CHALLENGE), x, y, incumbent (X or Y) | ADD and CHALLENGE have incumbent Y, DROP has incumbent X |
| `Evidence` | g (read-only array), S, gbar, sd, t, p, p\_flip, power, ucb, p\_ni | power is at δ\* and α\_eff |
| `Outcome` | decision, arm, label, modifiers, choice (X or Y), seeds\_read, stop\_reason, evidence | one row per decision and arm |
| `Truth` | mu, se, region (X, Y or ZONE), ambiguous | region X means μ ≥ δ\*, Y means μ ≤ 0 |
| `IdentResult` | column\_status, component\_status, groups, null\_directions | statuses come from `contrast_status` |

### 7.3 Data (`tasks/`, `splits.py`)

- `tasks.synthetic.generate(task, n, gen, kappa) -> (X, y, columns)`. Columns are z01…z16, r1, r2, r3. The DGP is exactly as in section 4.1.
- `tasks.realdata.load(task, data_home, download) -> (X, y, columns, component_columns)`. It calls `fetch_covtype` or `fetch_california_housing` with `data_home` and `download_if_missing=download`. With downloading off and no local copy, it fails and names the expected path (open point O-4). `train` calls it once per real-data task in the main process before starting workers, so parallel workers never download the same files.
- `tasks.inject.add_components(X, columns, plan, gen, rows=None) -> (X, columns, components, tags)`. It adds null and redundant columns. Every new column is computed over all source rows; with `rows`, only the unit's rows are returned, so the full covtype matrix is never stacked with its injected columns. The values equal slicing the full result. `tags` maps each component to NATIVE, STRONG, WEAK, NULL, COPY\_EXACT, COPY\_0999 or COPY\_095.
- `splits.make(n_rows, sizes, gen) -> Splits(train, shards, audit)`. The index arrays are disjoint and read-only. Each split's digest goes into every cache key.

### 7.4 Models, training and the cache

- `models.build(family, kind, params, random_state)` returns the scikit-learn estimator or pipeline from section 4.2. `random_state = derive_seed(root, "train", task, stage, r, s) % 2**32`, because scikit-learn accepts seeds only below 2³².
- `models.per_example_loss(est, X, y, kind)`.
  - Classification: −log(max(p̂(yᵢ), 1e-15)), with the class column found through `est.classes_`. A class unseen in training gets probability 1e-15 and is counted in QC.
  - Regression: (yᵢ − ŷᵢ)² on the original scale.
- `train.fit_and_score(unit, config, seed_index, role)` drops the config's component columns, fits, scores, and returns losses with fit seconds, a warning count and a status (OK or FAILED). A configuration with no columns left is fitted as the feature-free baseline: the training class prior (classification) or the training mean (regression).
  - Role DECISION (seeds 0–19) and AA (200–219): per-example losses on shard Vₛ, float64.
  - Role ORACLE (100–119): the mean audit loss u\_{c,s} (float64), plus a running seed-sum of per-example audit losses stored as float32 for SE\_audit. The seed-sum is one entry per configuration, written after all its oracle seeds, so a resume refits them all. Oracle seed 100 + s also scores shard Vₛ (per-example losses, float64): the X stream of the A/A pairs (section 7.8), at one extra prediction per oracle fit and no extra fits.
- `cache.py` keys entries by (format, stage, task, family, replicate, split digest, data digest, config digest, seed index, role) under `cache/`. The data digest makes a change of the data, such as a new κ, a miss. The format number changes when an entry's content changes, so entries in an older layout are retrained, never misread. Writes go to a temporary file followed by `os.replace`, so an interrupted run resumes cleanly. A key mismatch is a miss, never a stale hit.

### 7.5 Statistics (`stats.py`)

These are pure functions of arrays and a generator, implementing exactly section 5.1:

- `gains(loss_x, loss_y) -> g`
- `t_test(g) -> (gbar, sd, t, p)`
- `power_t(delta, S, sd, alpha)`
- `ucb(g, alpha)`, `p_ni(g, delta_star)`
- `p_flip(g)`, enumerated exactly for S ≤ 20
- `sign_flip(d, n_flip, gen, alternative)` and `cluster_bootstrap(values, blocks, strata, stat, n_boot, gen)`, which returns `percentile_interval` of the replicates.
- `ratio_bootstrap(num, den, strata, n_boot, gen)`: the same interval for a ratio of sums, from per-block totals (V1–V3).

### 7.6 Identifiability (`identify.py`)

This builds a linear working design and reuses the framework's Fisher spectrum.

1. Take the training rows and the columns of every component. Drop zero-variance columns first. Then code one-hot groups by reference, dropping the first remaining level (dropping the first level before an absent level is removed would leave the group collinear).
2. Standardize with ddof = 0. Then R = ZᵀZ/n has unit diagonal: it is the Fisher information of a Gaussian linear working model, up to scale.
3. Compute `sp = spectrum(R, TOL)`. For each column c, `se_c = contrast_se(R, e_c, TOL)`. With a unit diagonal, se\_c is the square root of the variance inflation factor, and it is infinite exactly when e\_c touches a null direction.
4. Column status is `contrast_status(se_c, 10.0)`: NON\_IDENTIFIABLE if infinite, WEAKLY\_IDENTIFIED if √VIF > 10 (VIF > 100), otherwise IDENTIFIED. This passes the dimensionless √VIF where `contrast_status` expects an SE.
5. Link two components when a column of each has |P\_ij| > 1e-6, where P is the orthogonal projector onto the null space of R. P is basis-invariant; a single null basis vector is not, and with several independent dependencies it would link unrelated columns. Also link them when a pair of their columns has partial correlation |Q\_ij| / √(Q\_ii Q\_jj) ≥ 0.9, with Q = pinv(R), and at least one of the two is WEAKLY\_IDENTIFIED. Groups are the connected components of the links.

At ρ = 0.999, √VIF ≈ 22, so the copy is flagged. At ρ = 0.95, √VIF ≈ 3.2, so the copy is not flagged; X6 measures what that costs. A component's status is the worst status among its columns.

### 7.7 Gate and rules (`gate.py`, `rules.py`)

- `gate.evidence(g, delta_star, alpha_eff) -> Evidence`.
- `gate.decide(ev, alpha_test, power_target, p_adjusted=None, linked=False) -> Verdict`. If `linked`, it returns NON\_IDENTIFIABLE. Otherwise it returns `comparison_verdict({"status": "EVALUATED", "delta": ev.gbar, "p": ev.p, "power": ev.power}, p_adjusted, EvalSpec(alpha=alpha_test, power_target=power_target))`. With fewer than 2 seeds the status is TOO\_FEW\_SEEDS, which gives NOT\_EVALUATED.
- `gate.sequential(g20, delta_star, alpha, power_target) -> (Verdict, seeds_read, stop_reason)` implements section 5.3. stop\_reason is RECOVERABLE, ABSENT, FUTILITY or MAX.
- `gate.choose(label, incumbent)`: RECOVERABLE gives X, ABSENT\_AT\_ADEQUATE\_POWER gives Y, and UNDERPOWERED, NOT\_EVALUATED or NON\_IDENTIFIABLE gives the incumbent.
- `rules.ARMS` is a registry of the arms in section 4.5. Each arm declares its seed budget, its loops and a pure `choose(decision, g_all) -> Outcome` that reads only the seed prefix it is entitled to.

### 7.8 Loops, A/A and endpoints

- `loops.single.run(unit)` builds the 2p D1 decisions and applies every D1 arm.
- `loops.parallel.run(unit)` computes `identify.analyse`, builds the group configurations, applies the D2 arms with Holm (`holm`), and returns each arm's final configuration.
- `loops.select.run(unit)` samples the K = 16 candidates and their order, then runs the champion–challenger sequence for each D3 arm. VERDICT\_SEQ's seeds for the incumbent are counted once.
- `aa.pairs(unit, shift_k)` builds A/A evidence for every D1 configuration c (section 3, V1): Y uses c's decision seeds 0–19; X uses the A/A stream 200–219 when c is the full configuration, and otherwise c's oracle seeds 100–119, each scored on shard Vₛ₋₁₀₀. Both are on the same shards. Y's losses are shifted by k·δ\*.
- `endpoints.py` computes E1–E7 from the cache only. The oracles of D2 final configurations are trained by `train` (section 8.5), so `decide` and `analyse` never train.
- `analysis.py` computes H1–H5, V1–V5 and X1–X7 exactly as in section 5, and writes the tables in section 12. Plots are an optional extra (`pip install .[plots]`, matplotlib). The core analysis writes data tables only.

**X3 construction.** X3 runs on classification tasks only (T1, T3), on the full configuration's V1 A/A pair of each unit (decision stream against A/A stream). It builds an `EvalData` with:

- cases: the 40,000 validation examples of the 20 shards
- versions: "Y" and "X"
- runs: the seed index
- success: whether the predicted class equals the label
- no slices

It then calls `case_paired_evidence(data, "Y", "X", OVERALL, EvalSpec(), alpha, n_perm)` and records the share of A/A pairs with p ≤ α.

### 7.9 Command line (`run.py`)

```text
python -m gatestudy.run --config configs/<stage>.yaml check   [--gate G-1 … G-8]
python -m gatestudy.run --config configs/<stage>.yaml train   [--workers N] [--cell T3/M2] [--loops D1,D2,D3,AA]
python -m gatestudy.run --config configs/<stage>.yaml decide
python -m gatestudy.run --config configs/<stage>.yaml analyse
python -m gatestudy.run --config configs/main.yaml  lock
```

- `run.py` sets `OMP_NUM_THREADS`, `MKL_NUM_THREADS` and `OPENBLAS_NUM_THREADS` to 1 before importing numpy. Spawned workers inherit them, so results do not depend on thread scheduling.
- `train` uses a spawn pool with one task per unit, as `calibrate.py` does. Each task builds its own data, and tasks share nothing.
- `lock` writes `PREREGISTRATION.md` (section 8.2). Every subcommand writes `provenance.json` next to its outputs.

## 8. Protocols, seeds and compute

The study runs in four stages: smoke, pilot, lock and main. Pilot and main draw disjoint data through the stage key. Nothing measured in the main stage can change a design choice, because every choice is frozen at lock.

### 8.1 Stages

1. **Smoke** (`configs/smoke.yaml`). T1, T2 and T4. Every listed task is required: a missing dataset is an error, never a skip, so the golden files depend on the config alone. Train 500 rows, 20 shards of 100, audit 2,000, R = 1, K = 4. It runs in minutes, and its outputs are the golden files for G-2.
2. **Acceptance gates.** G-1 to G-8 (section 9) must pass before the pilot. Before the pilot, one smoke run with `download: true` into a fixed `data_home` fetches T3 and T4 and runs their code paths end to end; `download` is then set back to false.
3. **Pilot** (`configs/pilot.yaml`). R = 5 per cell, stage key PILOT. It produces:
   - δ\* per (task, family)
   - κ for T1 and T2, iterated: if the median oracle effect of z08 under M2 is within ±25 % of δ\*, the pilot's κ is kept. Otherwise the pilot reruns at the κ interpolated from the median effects of z06–z10 in (log β, log effect), at most 3 rounds in all. If the third round still misses, its κ is locked and the miss is reported
   - the distribution of per-seed spread σ̂
   - mean fit seconds per (task, family, role)
   - the V5 projection
   - the study-power projection (section 5.8)
   - the compute projection (section 8.4)
4. **Lock.** δ\*, κ, R and the scikit-learn version are written into `configs/main.yaml`. Then `run.py lock` writes `PREREGISTRATION.md` (section 8.2).
5. **Main.** `train`, then `decide`, then `analyse`, all with stage key MAIN.
6. **Report.** All tables in section 12, and the figures listed in section 5.9.

### 8.2 Preregistration lock

`PREREGISTRATION.md` holds:

- section 3 of this document, verbatim
- the sha256 of `configs/main.yaml`
- the sha256 of every file in `src/gatestudy/`, sorted by path
- the framework's git commit
- the versions of Python, numpy, scipy and scikit-learn
- the date

`decide` and `analyse` on MAIN recompute these hashes and refuse to run if any differ. The only override, `--unlocked`, labels every output EXPLORATORY.

### 8.3 Seed keys

The root seed is 20261208. Every generator is derived from it with `core.rng`, so results do not depend on call order or on process scheduling.

| Purpose | Derivation |
| --- | --- |
| synthetic data | `derive(root, "data", task, stage, r)` |
| splits | `derive(root, "split", task, stage, r)` |
| injected components | `derive(root, "inject", task, stage, r)` |
| training seed s | `derive_seed(root, "train", task, stage, r, s) % 2**32`, with s in 0–19 (decision), 100–119 (oracle), 200–219 (A/A) |
| D3 candidates | `derive(root, "hpo", task, family, stage, r)` |
| D3 challenger order | `derive(root, "order", task, family, stage, r)` |
| study-level sign flips | `derive(root, "flip", hypothesis_id)` |
| study-level bootstrap | `derive(root, "boot", analysis_id)` |

The training seed does not depend on the configuration. That is what gives each pair common random numbers.

### 8.4 Compute and storage

For a D1/D2 unit with p components, g group configurations and f extra final D2 configurations:

```latex
\text{fits}_{\text{D1/D2}} = (1 + p + g)\,(20 + 20) + 20 + 20f, \qquad \text{fits}_{\text{D3}} = 16 \times (20 + 20)
```

The projected CPU-hours are the sum over cells of R × fits × mean fit seconds ÷ 3,600, with fit times taken from the pilot. The main stage starts only if the projection is within `compute.cpu_hours_max` (open point O-2).

If the projection is over budget, these reductions are applied in order until it fits. Each is pre-registered and reported:

1. Oracle seeds 20 → 10 for M3, only if the pilot's V5 projection still passes.
2. R 30 → 20, only if the section 5.8 projection still gives SE ≤ 0.01.
3. Drop cell T3 × M3 from D1 and D2.

Storage is dominated by the float32 per-example sums of audit loss, about 0.8 MB per configuration at 200,000 audit rows. The estimate for the main stage is about 14 GB in `cache/`.

### 8.5 Orchestration

- `train` runs one task per unit on a spawn pool (`--workers`). Each task builds its own data, writes cache entries atomically and shares nothing with other tasks. A second phase, after δ\* is known, runs the D2 arms on the cached evidence and trains the oracle of every final configuration not yet trained.
- A rerun skips completed entries, so an interrupted run resumes where it stopped.
- `decide` and `analyse` run in a single process. They read only the cache, and if any needed entry is missing they fail and list the missing keys.
- Every output directory `results/<stage>/` holds `provenance.json`: the gatestudy, core and evalcore versions, the git commit, whether `src/` is clean, the config sha256, the command line, the package versions, the platform, the root seed and UTC start and end times.

## 9. Validation and acceptance gates

The pilot cannot start until gates G-1 to G-4 and G-6 to G-8 pass on the smoke stage. G-5 is decided on pilot data before lock. The unit tests run on every change.

### 9.1 Acceptance gates

| Gate | Checks | Pass if |
| --- | --- | --- |
| G-1 boundary | AST scan of `src/gatestudy/` | only `framework.py` imports `core` or `evalcore`; no forbidden framework package is imported; no framework name starts with an underscore; no `src.` imports |
| G-2 determinism | the smoke stage run twice in fresh processes, with `--workers 1` and `--workers 4` | every TSV is byte-identical across runs and equal to `tests/golden/` (provenance timestamps and the wall-clock `seconds` column of `fits.tsv` excluded) |
| G-3 gate null control | pure simulation: gₛ \~ N(0, σ²), 100,000 repetitions at S = 5, 10, 20, and VERDICT\_SEQ at δ\*/σ ∈ {0.25, 0.5, 1} | P(RECOVERABLE) upper Wilson bound ≤ α + 0.005. Heavy-tailed gₛ (t with 3 degrees of freedom) is reported only |
| G-4 power formula | the same simulation at μ ∈ {0.5, 1, 2}·σ, with the true σ given to `power_t` | \|simulated detection rate − `power_t`\| ≤ 0.01 |
| G-5 oracle precision | pilot projection of V5 at the main stage's oracle seeds | each cell passes, or it is marked exploratory at lock |
| G-6 identifiability truths | fixed small designs | exact duplicate and x₃ = x₁ + x₂ give NON\_IDENTIFIABLE; a reference-coded one-hot group gives no NON\_IDENTIFIABLE; a zero-variance column is dropped; independent columns are IDENTIFIED; ρ = 0.999 is WEAKLY\_IDENTIFIED |
| G-7 framework pins | the framework behaviours the study relies on (section 9.2) | every pin holds |
| G-8 fit health | smoke and pilot runs | FAILED fits ≤ 1 % per cell; unseen-class and `ConvergenceWarning` rates are reported |

G-3 and G-4 check the formulas. V1–V3 check the same rules on real model refits with an estimated σ. A rule can pass G-3 and still fail V1 when real seed spreads are far from normal, so both are needed.

### 9.2 Framework pins (`tests/test_framework_pin.py`)

These tests fail when a framework change would silently change the study's meaning.

1. `comparison_verdict` rule order: p ≤ α gives RECOVERABLE whatever the power. p > α with power ≥ target gives ABSENT\_AT\_ADEQUATE\_POWER. Otherwise UNDERPOWERED. It reads only `alpha` and `power_target` from the `EvalSpec`.
2. `holm` on known vectors agrees with `core.verdict.holm` when there is no NaN, and leaves NaN entries as NaN without counting them as tests.
3. `contrast_status` returns NON\_IDENTIFIABLE for an infinite value, WEAKLY\_IDENTIFIED above the threshold and IDENTIFIED otherwise.
4. `spectrum` finds exactly one null direction for a 3 × 3 matrix of rank 2, and `contrast_se` is infinite for a contrast along it.
5. `wilson(5, 100)` equals the value recorded when the study was set up.
6. `derive` and `derive_seed` give the recorded values for fixed keys.
7. `case_paired_evidence` returns the keys X3 reads: status, delta, p and power.

### 9.3 Unit tests

| File | Covers |
| --- | --- |
| `test_boundary.py` | G-1 |
| `test_framework_pin.py` | G-7 |
| `test_stats.py` | `t_test` equals `scipy.stats.ttest_1samp(alternative="greater")`; `p_ni ≤ α` exactly when `ucb ≤ δ*`; exact `p_flip` on small hand-checked cases; the σ̂ = 0 edge cases |
| `test_gate.py` | every sequential stop reason; Bonferroni α per look; the `choose` table for both incumbents; NOT\_EVALUATED at S < 2 |
| `test_rules.py` | a property test that VERDICT@5 and SIG@5 choose identically when the incumbent is Y, over random g; that each arm reads only its seed prefix |
| `test_identify.py` | G-6, plus the grouping links |
| `test_tasks.py` | Var η = Σβ² + 0.25 within Monte Carlo tolerance; T2 true-function R² ≈ 0.5; copy correlations within ± 0.005 of target at n = 10,000; permuted nulls uncorrelated with y; splits disjoint with the stated sizes |
| `test_models.py` | the mean of `per_example_loss` equals `sklearn.metrics.log_loss` and `mean_squared_error` on toy data; unseen-class handling |
| `test_cache.py` | atomic writes; a key mismatch is a miss; resume after an interruption |
| `test_endpoints.py` | region boundaries (μ = 0 is region Y, μ = δ\* is region X); regret; joint-drop error |
| `test_analysis.py` | `sign_flip` rejects on shifted data and holds α on null data; the bootstrap is stratified by task |
| `test_determinism.py` | G-2 against `tests/golden/` |

## 10. Threats to validity

The largest risks are the choice of δ\*, oracle error near the zone boundaries, and a noisy plug-in variance at five seeds. Each one has a measurement in the design, not only an argument.

| Threat | Consequence | Mitigation |
| --- | --- | --- |
| Synthetic tasks designed by the study's authors | the design favours the gate | two real-data tasks; all arms and cells reported; locked before the main stage |
| U(c) is conditional on the training set | the truth differs from performance after retraining on new data | stated as the estimand: the decision is about this training set |
| Oracle error near 0 or δ\* | decisions scored against the wrong region | V5 precision check; sensitivity analysis without oracle-ambiguous decisions |
| δ\* = 1 % of loss is a convention | conclusions could depend on it | X4 at 0.5× and 2×; per-cell reporting |
| Plug-in σ̂ from five seeds is noisy | the power forecast, and so ABSENT, is unreliable | V2 and V3 measure it on exact truths; a pooled σ is future work |
| Heavy-tailed seed spread, such as diverging MLP runs | the t-test misbehaves | the exact sign-flip sensitivity analysis; G-3 reports heavy tails |
| Dependence: ADD and DROP share evidence; families share data | inflated precision | inference over (task, replicate) blocks; ADD and DROP also reported separately |
| S̄ is chosen from the data and rounded up | the matched budget is not exact | rounding up gives fixed arms more compute, so the bias works against H1 |
| VERDICT equals SIG when the incumbent is Y | overstated benefit | stated in section 2 and not counted; the claims rest on DROP decisions, sequential allocation and grouping |
| Tabular data, scikit-learn models, at most 20,000 training rows | limited external validity | stated scope; no claim about large networks or LLM pipelines |
| Linear working model for identifiability | nonlinear redundancy goes undetected | stated limitation; X6 measures partial redundancy |
| scikit-learn version changes randomness | results not reproducible | exact version pinned at lock and recorded in provenance |
| Analysis choices made after seeing data | inflated findings | the lock hashes the config and code; post-lock changes are labelled EXPLORATORY |
| Many arms and endpoints | false positives | one primary hypothesis; gatekeeping, then Holm; exploratory results carry no claims |

## 11. Milestones, deliverables and open points

The work runs in nine milestones, each closed by a checkable exit criterion. No dates are set yet.

| Milestone | Delivers | Exit criterion |
| --- | --- | --- |
| M0 Scaffold | folder layout, `pyproject.toml`, `framework.py`, boundary test | G-1 passes; the framework imports under the chosen setup (O-1) |
| M1 Data and training | `tasks/`, `splits.py`, `models.py`, `train.py`, `cache.py` | their unit tests pass; the smoke stage trains end to end |
| M2 Statistics and gate | `stats.py`, `identify.py`, `gate.py`, `rules.py`, pin tests | G-3, G-4, G-6 and G-7 pass |
| M3 Loops and endpoints | `loops/`, `aa.py`, `oracle.py`, `endpoints.py`, `analysis.py` | smoke outputs are deterministic and stored as golden files (G-2); G-8 on smoke |
| M4 Pilot | pilot results: δ\*, κ, σ̂, fit times, projections | G-5 decided per cell; G-8 on pilot; compute projection within budget after the section 8.4 reductions |
| M5 Lock | completed `configs/main.yaml`, `PREREGISTRATION.md` | hashes recorded; `src/` clean |
| M6 Main run | the full cache and `results/main/` | every unit trained; failures within section 5.6 limits |
| M7 Analysis and report | the section 12 tables, the figures, a written report | every hypothesis, criterion and exploratory analysis reported |
| M8 Extraction | an independent repository | steps 1–5 of section 6.3 complete; tests and golden files pass there |

**Open points**

- [ ] O-1 Is the framework installable as a package from the repository root? This decides between the path setup and editable installs (section 6.2).
- [ ] O-2 The CPU-hour budget `compute.cpu_hours_max` for the main stage.
- [ ] O-3 The exact scikit-learn version to pin. It must be 1.4 or later.
- [ ] O-4 Network access to download covtype and California housing, or a local `data_home` that already holds them.
- [ ] O-5 Confirm equal costs for the two error types in the primary endpoint. X5 shows the 2:1 and 1:2 weightings either way.
- [ ] O-6 Confirm δ\* = 1 % of the full model's expected loss.
- [x] O-7 Python 3.12 or later (the framework requires it).

## 12. Appendix

The configuration below is the complete main-stage schema. Fields marked `null` are filled at lock from the pilot. `config.py` rejects a file that leaves any of them empty on MAIN, and lists every problem at once.

### 12.1 `configs/main.yaml`

```yaml
study: gate_study
stage: MAIN                      # SMOKE | PILOT | MAIN
root_seed: 20261208
alpha: 0.05
power_target: 0.8
delta_star_rel: 0.01             # delta_star = 0.01 x pilot median U(full)
delta_star:                      # loss units, set at lock
  T1/M1: null
  T1/M2: null
  T1/M3: null
  T2/M1: null
  T2/M2: null
  T2/M3: null
  T3/M1: null
  T3/M2: null
  T3/M3: null
  T4/M1: null
  T4/M2: null
  T4/M3: null
kappa: {T1: null, T2: null}      # weak-feature scale, set at lock
replicates: 30
seeds: {decision: 20, oracle: 20, aa: 20, s0: 5, looks: [5, 10, 15, 20]}
futility_power: 0.4              # 0.5 x power_target
tasks:
  T1: {source: synthetic, kind: classification, train: 10000, shards: 20, shard_size: 2000, audit: 200000}
  T2: {source: synthetic, kind: regression, train: 10000, shards: 20, shard_size: 2000, audit: 200000}
  T3: {source: covtype, kind: classification, train: 20000, shards: 20, shard_size: 2000, audit: 200000, null: 6}
  T4: {source: california_housing, kind: regression, train: 5000, shards: 20, shard_size: 300, audit: rest, null: 4}
redundant: {exact: 1, rho: [0.999, 0.95]}
families: [M1, M2, M3]
d3: {families: [M2, M3], k: 16}
identifiability: {inflation_max: 10.0, link_corr: 0.9, null_loading: 1.0e-6}
oracle: {ambiguity_se: 2.0}
analysis:
  n_flip: 10000
  n_boot: 10000
  ni_margin: 0.02
  seed_cap_h3: 12
  validity_tol: 0.025
  v2_tol: 0.05
  calib_tau: 0.10
  se_target: 0.01
  max_replicates: 50
data_home: ~/scikit_learn_data
download: false
sklearn_version: null            # exact pin, set at lock
compute: {workers: 32, cpu_hours_max: null}
```

### 12.2 D3 search space

Parameters not listed keep the fixed values in section 4.2. Log-uniform integers are drawn on the log scale and rounded.

| Family | Parameter | Distribution |
| --- | --- | --- |
| M2 | learning\_rate | log-uniform on \[0.01, 0.3\] |
| M2 | max\_leaf\_nodes | log-uniform integer on \[7, 63\] |
| M2 | min\_samples\_leaf | log-uniform integer on \[5, 100\] |
| M2 | l2\_regularization | log-uniform on \[1e-4, 1.0\] |
| M3 | hidden\_layer\_sizes | uniform over (64,), (128,), (64, 64), (128, 64) |
| M3 | alpha | log-uniform on \[1e-5, 1e-1\] |
| M3 | learning\_rate\_init | log-uniform on \[1e-4, 1e-2\] |

### 12.3 Output tables (`results/<stage>/`)

Every table is tab-separated with a header row, sorted by its key columns, so files compare byte for byte. All tables carry the key columns stage, task, family and replicate.

| File | One row per | Columns beyond the key |
| --- | --- | --- |
| `decisions.tsv` | D1 decision and arm | loop, decision\_id, kind, component, incumbent, arm, label, modifiers, choice, seeds\_read, stop\_reason, gbar, sd, p, p\_adjusted, power, ucb, p\_ni, p\_flip, mu, se\_mu, region, ambiguous, error |
| `aa.tsv` | A/A pair, shift, incumbent and arm | component (empty for the full configuration), stream (AA or ORACLE), shift\_k, arm, incumbent, S, label, choice, p, power, power\_true |
| `ablations.tsv` | D2 unit and arm | arm, dropped, groups, u\_final, u\_full, joint\_error, n\_dropped, n\_retained\_null |
| `selections.tsv` | D3 unit and arm | arm, selected\_digest, pairs\_read, reported\_loss, u\_selected, u\_best, regret, optimism |
| `configs.tsv` | oracle configuration | config\_digest, dropped, params, u, se\_seed, se\_audit, n\_oracle, n\_failed |
| `identifiability.tsv` | column | column, component, tag, status, sqrt\_vif, group, source |
| `fits.tsv` | fit | config\_digest, seed\_index, role, status, seconds, warnings, unseen\_class |
| `hypotheses.tsv` | hypothesis | id, estimate, ci\_lo, ci\_hi, p, p\_holm, rejected |
| `validity.tsv` | criterion, cell, arm and setting | id, arm, k, S, n, rate, ci\_lo, ci\_hi, forecast, threshold, passed, note |
| `gains.tsv` | D1 pair | component, tag, failed, mu, se\_mu, se\_seed, se\_audit, the per-seed gains |
| `cells.tsv` | cell | δ\* and its source, S̄ for D1 and D3, number of units |
| `sensitivity.tsv` | sensitivity analysis (section 5.7) | id, variant, estimate, ci\_lo, ci\_hi, p |
| `exploratory/X1.tsv` … `X7.tsv` | exploratory estimate | per analysis |
| `provenance.json` | run | section 8.5 |

### 12.4 Glossary

| Term | Meaning |
| --- | --- |
| arm | a decision rule applied to cached evidence |
| unit | one (task, family, replicate) |
| block | one (task, replicate): the independent unit of inference |
| cell | one (task, family) |
| incumbent | the configuration kept when the evidence is UNDERPOWERED |
| μ | true effect U(Y) − U(X); positive means X is better |
| δ\* | the smallest effect that matters, in loss units |
| indifference zone | 0 < μ < δ\*, where either choice is acceptable |
| oracle | 20 held-out seeds scored on the audit set, giving U(c) |
| S̄ | the compute-matched seed budget (section 5.4) |
| common random numbers | both configurations of a pair trained with the same seed |
| RECOVERABLE | significant evidence that X is better |
| ABSENT\_AT\_ADEQUATE\_POWER | not significant, with power ≥ target to detect δ\* |
| UNDERPOWERED | neither of the above |
| NON\_IDENTIFIABLE, WEAKLY\_IDENTIFIED | a component's columns touch a Fisher null direction, or have √VIF > 10 |
