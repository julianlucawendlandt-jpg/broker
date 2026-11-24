# Evaluation core and n8n connector

This document describes two new parts of the repository:

- **`src/evalcore/`**: a second core for evaluating agents and workflows;
- **`src/data/n8n/`**: a connector that feeds it from n8n executions, and finds step patterns
  in the executions with the discovery modules (section 8).

There is no TDD spec behind this code yet. This document stands in for one. Tests are in
`test/test_evalcore.py`, `test/test_data_n8n.py` and `test/test_data_n8n_steps.py`, plus two
rules in `test/test_data_boundary.py`.

## 1. Why a second core

The recoverability core (`src/core/`) conditions on each unit's total and asks *where* the
counts fall. Agent evaluation asks different questions:

- *How often* does a case run succeed?
- In which slice does it fail?
- Did a new version change that?

Those are binomial questions, so `evalcore` uses a binomial likelihood. It keeps the
recoverability core's method unchanged:

- held-out gain on data the fit never saw;
- permutation nulls;
- power by planting an effect into the real data's template;
- the minimal detectable effect;
- the verdict labels;
- seeded random streams that don't depend on call order (`core.rng`).

**Cases carry the independence.** Folds, bootstraps and permutations move whole cases. Repeat
runs of a case only measure flakiness. Treating 600 cases × 3 runs as 1,800 independent
observations would make every interval too narrow.

## 2. Input

`EvalData` holds one record per case run:

- the case;
- the version;
- the run, meaning the pass over the case set (for n8n: `run_id/repeat`);
- success;
- the failure stage.

It also holds the slices: one boolean per case, fixed across runs.

`EvalSpec` sets the following:

| Field | Meaning |
|---|---|
| `hypotheses` | the slices to test (default: all) |
| `baseline` | the slices every model adjusts for (at most 4) |
| `versions` | the versions whose slices are tested |
| `comparisons` | the version pairs to compare (default: each version against the one before it) |
| `delta_star` | the drop in success rate that matters (absolute; default 0.10) |
| `alpha`, `power_target` | 0.05, 0.8 |
| `n_folds`, `n_perm`, `n_boot`, `n_sim` | 5, 1000, 1000, 200 |
| `min_cases` | 10: the fewest cases inside and outside a slice, or shared by a comparison scope |
| `multiplicity` | `HOLM` (default) or `NONE` |
| `prior_sd` | 2.5: the ridge prior on the logistic slopes (log odds) |
| `seed` | the seed of every random stream |

The entry point is `evalcore.run.analyse(data, spec) -> EvalReport`.

## 3. What it computes

### Version summaries (`rates.summary`)

For each version:

- **The success rate.** This is the mean over cases of each case's success share. A case run
  three times counts once.
- **A 95 % interval** from a case bootstrap.
- **`flaky_share`:** among cases run at least twice, the share with mixed outcomes.
- **`icc`:** the share of outcome variance due to the case. 1 means outcomes are fully
  determined by the case; 0 means pure run-to-run noise.
- **Failures by stage.**

### Slice rates (`rates.slice_rate`)

The success rate inside and outside each slice, and their difference. All three have case
bootstrap intervals.

### Slice findings (`slices.evidence`)

The question is "does this slice explain the version's failures, beyond the baseline slices?"
This is the counterpart of the recoverability core's T4 to T9:

| Step | Recoverability core | evalcore |
|---|---|---|
| Model | positional multinomial GLM | logistic regression on cell aggregates: baseline slices, plus the hypothesis slice for the candidate |
| Held-out gain `g` | per replicate pair | per case run, from 5 case folds: fit on the training cases, score on the held-out cases; interval from a case bootstrap |
| Consistency | every cross pair `g > 0` | the same fold models scored on each run alone (`REPEAT_INCONSISTENT` / `SINGLE_RUN`; a modifier, never a gate) |
| Null | shuffled feature | the slice's labels shuffled across cases within each baseline cell |
| Power | planted effect, simulated | a drop of `delta_star` planted into the slice; template from the baseline model's rates, with the observed case-to-case variation as a beta distribution with intraclass correlation `icc` |
| Minimal detectable effect | forecast | bisection over the planted drop, with common random numbers |
| Identifiability | mechanistic model | `NON_IDENTIFIABLE` when the slice is constant within every baseline cell; `WEAKLY_IDENTIFIED` when the baseline explains ≥ 90 % of its variance; `OVERLAPS_SLICE` when another slice correlates with it at \|φ\| ≥ 0.8 (exact complements excluded) |

Every model is additive in binary indicators. Its likelihood therefore depends only on
success and run counts per cell, and fits run on a handful of cells, batched over
permutations and simulations. One analysis of 14 slices × 4 versions takes about 20 s.

### Comparisons (`compare.evidence`)

The question is "did the success rate change from the reference to the candidate?"

- **Paired by case.** Each shared case contributes `d = share(candidate) − share(reference)`.
  The change is the mean of `d` over the cases in scope: all cases, or one slice.
- **Interval:** a case bootstrap.
- **p:** random sign flips of `d`, the exact randomisation test for paired data.
- **Power:** a drop of `delta_star` is planted into the candidate. Each case's success
  probability is drawn from its posterior under a beta prior fitted to the pooled runs, so hard
  cases stay hard in both versions.
- **Slice specificity.** For a slice scope, `excess` is the slice's change minus the other
  cases' change, with an interval. `SLICE_SPECIFIC` means that interval excludes 0: the change
  is concentrated in this slice, or spares it.

### Multiplicity

- **Slice findings:** Holm over the slices of one version.
- **Comparisons:** two families per version pair. The overall change is the primary test, at
  `alpha`. The slices are Holm-adjusted among themselves.
- **Power:** computed at `alpha / m`, the level the smallest Holm-adjusted p value must reach.
  A "ruled out" therefore stays valid after the adjustment. Enough permutations are drawn for
  p to reach that level.

## 4. Verdict rules (`evalcore/verdict.py`)

The labels are the recoverability core's labels. The report renders them in words:

| Label | Rendered as |
|---|---|
| RECOVERABLE | "confirmed" |
| ABSENT_AT_ADEQUATE_POWER | "ruled out" |
| UNDERPOWERED | "not enough evidence" |
| NON_IDENTIFIABLE | "cannot be separated from the baseline slices" |
| NOT_EVALUATED | "not evaluated" |

**Slice finding.** The first matching rule wins:

1. too few cases → `NOT_EVALUATED`;
2. structurally confounded with the baseline → `NON_IDENTIFIABLE`;
3. adjusted p ≤ α and the gain interval > 0 → `RECOVERABLE`;
4. adjusted p ≤ α otherwise → `UNDERPOWERED`;
5. power ≥ target → `ABSENT_AT_ADEQUATE_POWER`;
6. otherwise → `UNDERPOWERED`.

Modifiers on a slice finding:

- `FAILS_MORE` / `FAILS_LESS`
- `TRANSFER_IMPRECISE`
- `REPEAT_INCONSISTENT` / `SINGLE_RUN`
- `WEAKLY_IDENTIFIED`
- `OVERLAPS_SLICE`

**Comparison.** The first matching rule wins:

1. too few shared cases → `NOT_EVALUATED`;
2. adjusted p ≤ α → `RECOVERABLE`, with `REGRESSION` or `IMPROVEMENT`;
3. power ≥ target → `ABSENT_AT_ADEQUATE_POWER`, read as "no drop of `delta_star` or more";
4. otherwise → `UNDERPOWERED`.

`SLICE_SPECIFIC` can be added in any of these cases.

## 5. n8n connector (`src/data/n8n/`)

```
export N8N_API_KEY=...            # never in a file
export N8N_BASE_URL=https://n8n.example.com
python -m data.n8n pull    --mapping examples/n8n/invoice_testbed.json --snapshot tmp/n8n/s.json
python -m data.n8n analyse --mapping examples/n8n/invoice_testbed.json --snapshot tmp/n8n/s.json \
                           --out tmp/n8n/report [--compare A:B] [--hypotheses ...] [--list]
```

### Mapping (`mapping.py`)

A JSON file per workflow says which node holds the records and which fields are what:

- **the record node** (`result_node`);
- **the case, run, success and stage fields.** `stage` is a list; the first non-empty field
  wins, e.g. `["failed_stage", "outcome"]`, so wrong answers get a stage too;
- **the version**, in one of three modes:
  - `fingerprint` (default): a hash of the executed workflow definition, without sticky notes,
    node positions, ids and settings. Cosmetic edits therefore don't split a version;
  - `workflow_version`: n8n's id, which changes on every save;
  - a field: e.g. the testbed's `agent_version`;
- **slices**, of three kinds:
  - `categorical`: one slice per value. With two values, only the rarer one is kept, because
    the other is its complement;
  - `boolean`;
  - `{"above": [..]}`: one slice per threshold;
- **combinations:** "a & b".

### Pull (`fetch.py`)

1. Lists the workflow's executions and skips the unfinished ones.
2. Fetches each new execution with `includeData=true`.
3. Keeps only the mapped fields of the result node's items. Node outputs, prompts and the
   workflow definition are dropped right after extraction; the definition survives only as its
   fingerprint.
4. If an execution stopped before the result node, takes the case from `input_node` and records
   a failure at stage `EXECUTION_<STATUS>`.

The snapshot merges with earlier pulls, because n8n deletes finished executions after its
retention period (14 days on the test instance). It carries a content hash that `load`
verifies.

**A pull has to run more often than the retention period.** Adding a field to the mapping
needs a new snapshot, and executions that were already pruned cannot be fetched again.

### Build (`build.py`)

Snapshot + mapping → `EvalData`.

- **Attributes:** a case takes the latest value each attribute had in any of its records.
- **Dropped cases:** cases without a value of some slice field are dropped. `info` reports them.
- **Dropped slices:** constant slices are dropped.
- **Reused case ids:** ids whose attributes differ between runs are listed in
  `attribute_conflicts`, and the report warns about them. Such an id was reused for a different
  case, which makes paired comparisons of it unsound.

### Export (`export.py`)

Writes:

- `summaries.tsv`, `slice_rates.tsv`, `findings.tsv`, `comparisons.tsv`;
- `report.json`: every number, plus the build info;
- `summary.md`: the verdicts in words.

## 6. Not built yet

- **Grader correction with human labels.** Skipped for now, as agreed.
- **Sequential monitoring.** Repeated looks at a growing snapshot raise the false-alarm rate.
  This needs alpha spending or always-valid intervals before the connector runs on a schedule.
- **Reweighting** from the test mix to the production mix.
- **Service and UI.** There are no endpoints, and the existing pages show the recoverability
  core only. Exposing `evalcore` through the service is an API change, still to be agreed.
- **Scheduling the pull.** Cron or an n8n schedule; nothing is set up.

## 7. Run features (`evalcore/runfeatures.py`)

A run feature is one bool per case run: something that happened in that run, such as a step
pattern. Unlike a slice it can differ between the runs of one case. `EvalData.features` holds
them; a hypothesis can name a slice or a run feature, and the baseline takes slices only.

The test is the slice test with the run as the unit:

| Step | Slice | Run feature |
|---|---|---|
| Model | baseline + slice indicator, per case | baseline + feature indicator, per run |
| Folds, gain interval, repeat consistency | by case | by case (a case's runs stay together) |
| Null | slice shuffled across cases within baseline cells | `WITHIN_CASE`: the feature shuffled among the runs of each case; `BETWEEN_CASES` only when it never varies within a case |
| Power | drop planted into the slice's cases | drop planted into the runs with the feature, on the same beta template |

The within-case null is what separates a step that *causes* failures from a step that merely
happens on hard cases. Every case keeps how often the feature occurred in it, so a feature that
marks hard cases keeps its apparent effect in the null and is not confirmed. It needs repeats:
at least `min_cases` cases must have runs with and without the feature. With one run per case
the between-case null is used and the verdict carries `BETWEEN_CASES_ONLY` (case difficulty is
not separated from the feature). Cases with mixed runs but too few of them give
`TOO_FEW_INFORMATIVE_CASES`.

Run features are not compared between versions.

## 8. Step discovery on n8n executions

```
python -m data.n8n pull     --mapping examples/n8n/invoice_agent_v2.json --snapshot tmp/n8n/v2.json
python -m data.n8n discover --mapping examples/n8n/invoice_agent_v2.json --snapshot tmp/n8n/v2.json                             --out tmp/n8n/v2_report [--version V] [--max-features 30]
```

### Trajectories (`trajectory.py`)

With `"trajectory": true` the pull keeps every node run of an execution, in execution order, as
its flattened fields (lists as `[]`). It leaves out, before anything is written:

- **identifiers and timestamps:** ids of the execution, workflow and tool calls, resume tokens,
  start times, the parent execution, the credentials blob, and any value that looks like an id
  (UUID, `call_...`, a long hex or mixed letter-digit token);
- **the case and run fields** of the mapping, wherever they appear;
- **`exclude_fields`**, anywhere: the grader's fields, the correct answer, a simulator's random
  draws, the case generator's labels;
- **the output data of `outcome_nodes`** (grading, result); their steps stay;
- **long text** (over 200 characters, e.g. prompts): replaced by a text class.

The input node's first item is kept as `case_input`: the case attributes.

### Strands (`encode.py`)

A run's position j is its j-th node run. Every field path is a strand (`node` is the node
name); a step without the field holds N/A (`.`). Each strand has its own alphabet of at most 32
symbols; a value becomes a symbol at the first level that leaves at most 31 values: raw, shape
(digits to 9, letter runs to a), form (runs of 9 collapsed), text class. The form of a value
(integer or decimal, thousands separator, error text) survives; its size does not.

Then, without losing information: strands that are constant or identical in every run are
dropped; copies of the case input are dropped; strands whose symbols correspond one to one at
every position of every run are merged (the first kept, the others listed as aliases).

On 100 invoice-agent executions this gave 140 field paths and about 40 strands.

### Discovery and confirmation (`discover.py`)

1. One version's runs; the cases split by a seeded hash: half for discovery, half for
   confirmation. A case's runs never straddle the split.
2. `DiscoveryData` over the discovery runs: units = runs, `groups` = their cases (the modules'
   two folds then keep a case together), profile = one read in the bin `success` or the failure
   stage, and every strand in `strands`.
3. Every module (`kmer_assoc`, `gapped_pair`) on every strand (`data.strand(name)`), with step
   parameters: k-mers of 1 to 3 steps, presence only, no windows; pairs of single steps up to
   20 steps apart. Candidates are screened and deduplicated as in adapter discovery, pooled over
   strands and modules, and the best 30 by score become run features `F01 ..`.
4. The confirmation runs become EvalData with those run features, and slices from the case
   input (booleans; categories with up to 12 values; numbers split at the median). `analyse`
   tests all of them with Holm over the family.

The report names each feature by its pattern in the strand's values, e.g.
`tool_out.response: [999]` (a tool returned a three-digit integer).

### `DiscoveryData` extension

`DiscoveryData` gained `strands` (name -> `Strand(sequences, alphabet, legend)`, aligned with
the units' sequences) and `groups`. `strand(name)` gives the same units with one strand as
`sequences`, so the existing modules run on any strand unchanged. `patterns.parts_of` splits a
single replicate by group parity when groups are given. Adapter discovery passes neither and
behaves as before.

## 9. First result on the invoice testbed (Nov 23, 2026)

**The data:** 720 case runs. The 600-case run had one repeat, so every finding carries
`SINGLE_RUN`. The versions are identified by fingerprint:

| Version | Runs | What it is |
|---|---|---|
| `fp-8d89670ed0` | 100 | gpt-4o-mini, old prompt |
| `fp-c870c4edb4` | 600 | gpt-4o-mini, new prompt and grader |

**Findings:**

- **The new prompt is a confirmed improvement.** It is +11 pts on the 100 shared cases (95 % CI
  +2 to +20, p = 0.036). Credit notes went from 0 % to 100 % (`SLICE_SPECIFIC`).
- **Failure slices under the new prompt.** Foreign currency (0 %), line items (0 %) and `hard`
  (34 % against 92 %) are confirmed failure slices.
- **Undecided slices.** Document type, language, tables and long scans are "not enough
  evidence". With one repeat, the power to find a 10-point drop is 25–36 %, and the smallest
  findable drop is about 16 pts.
- **Reused case ids.** c0001 to c0009 carry different documents in the first smoke run than
  later, because the case table was regenerated in between.
