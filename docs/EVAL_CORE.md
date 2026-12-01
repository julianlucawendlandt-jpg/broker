# Evaluation core

This document describes **`src/evalcore/`**, a second core for evaluating agents and workflows,
and where its n8n input comes from (sections 5 and 8).

There is no TDD spec behind this code yet. This document stands in for one. Tests are in
`test/test_evalcore.py`, plus a rule in `test/test_data_boundary.py`.

**`src/data/n8n/` is gone** (persistent storage spec, section 13; docs/STORAGE.md). Pulling n8n
executions is now the service's `n8n` source (`src/sources/n8n.py`). Building `EvalData` from
them and exporting the results move to `data/evalinput.py`, `data/evalexport.py` and
`python -m data.evaluate`, which are not written yet. **Until then, evalcore has no entry
point:** `evalcore.run.analyse` has no caller outside the tests.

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

## 5. n8n executions (`src/sources/n8n.py`)

The service pulls them (docs/STORAGE.md): a source with connector `n8n` holds the config and
the API key (encrypted, never returned), and each `POST /api/v1/sources/{id}/pulls` stores a
snapshot with `executions.jsonl` (the acquired records) and `runs.jsonl` (workflow-run
records, `data.adapters.workflow`). `examples/n8n/` holds source bodies for the testbeds; add
`"secret"` before sending one.

### Config (was the mapping)

The old mapping file, without `name` and `combinations`, with `base_url` required:

- **the record node** (`result_node`);
- **the case, run, success and stage fields.** `stage` is a list; the first non-empty field
  wins, e.g. `["failed_stage", "outcome"]`, so wrong answers get a stage too;
- **the version**, in one of three modes:
  - `fingerprint` (default): a hash of the executed workflow definition, without sticky notes,
    node positions, ids and settings. Cosmetic edits therefore don't split a version;
  - `workflow_version`: n8n's id, which changes on every save;
  - a field: e.g. the testbed's `agent_version`;
- **`attributes`** (was `slices`): the case fields kept. Their slice kinds (`categorical`,
  `boolean`, `{"above": [..]}`) and the combinations belong to the evalcore input, which is not
  written yet.

### Pull

1. Lists the workflow's executions and skips the unfinished ones.
2. Fetches each new execution with `includeData=true`.
3. Keeps only the configured fields of the result node's items. Node outputs, prompts and the
   workflow definition are dropped right after extraction; the definition survives only as its
   fingerprint.
4. If an execution stopped before the result node, takes the case from `input_node` and records
   a failure at stage `EXECUTION_<STATUS>`.

Each pull merges with its parent snapshot, because n8n deletes finished executions after its
retention period (14 days on the test instance).

**A pull has to run more often than the retention period.** Changing a field the pull acquires
starts a new lineage (`LINEAGE_CHANGED`, then `new_lineage: true`), and executions that were
already pruned cannot be fetched again. An old `n8n-snapshot/1` file is imported with
`python -m service.tools import-n8n-snapshot`.

### Build and export (not written yet)

Planned as `data/evalinput.py` (workflow-run records plus a slice config → `EvalData`) and
`data/evalexport.py`, behind `python -m data.evaluate`. The removed build did this:

- **Attributes:** a case takes the latest value each attribute had in any of its records.
- **Dropped cases:** cases without a value of some slice field are dropped. `info` reports them.
- **Dropped slices:** constant slices are dropped.
- **Reused case ids:** ids whose attributes differ between runs are listed in
  `attribute_conflicts`, and the report warns about them. Such an id was reused for a different
  case, which makes paired comparisons of it unsound.

The removed export wrote `summaries.tsv`, `slice_rates.tsv`, `findings.tsv`, `comparisons.tsv`,
`report.json` (every number, plus the build info) and `summary.md` (the verdicts in words).

## 6. Not built yet

- **Grader correction with human labels.** Skipped for now, as agreed.
- **Sequential monitoring.** Repeated looks at a growing snapshot raise the false-alarm rate.
  This needs alpha spending or always-valid intervals before the connector runs on a schedule.
- **Reweighting** from the test mix to the production mix.
- **Entry point.** `python -m data.evaluate` with its input and export modules (section 5).
- **Service and UI.** There are no endpoints, and the existing pages show the recoverability
  core only. Exposing `evalcore` through the service is an API change, still to be agreed.
- **Scheduling the pull.** Cron calling `POST /api/v1/sources/{id}/pulls`; nothing is set up.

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

A pull with `"trajectory": true` writes each run's steps into `runs.jsonl`; step patterns are
then found with

```
python -m data.stepdiscovery runs.jsonl --out patterns.json [--share 0.5] [--versions A,B]
```

and tested by the workflow-runs adapter (`data.adapters.workflow`) on the recoverability core,
with the patterns named in the manifest's `[annotation] patterns`. The cases used to find them
are held back from testing.

### Trajectories (`sources/n8n.py`, `sources/redact.py`)

With `"trajectory": true` the pull keeps every node run of an execution, in execution order, as
its flattened fields (lists as `[]`). It leaves out, before anything is written:

- **identifiers and timestamps:** ids of the execution, workflow and tool calls, resume tokens,
  start times, the parent execution, the credentials blob, and any value that looks like an id
  (UUID, `call_...`, a long hex or mixed letter-digit token);
- **the case and run fields** of the config, wherever they appear;
- **`exclude_fields`**, anywhere: the grader's fields, the correct answer, a simulator's random
  draws, the case generator's labels;
- **the output data of `outcome_nodes`** (grading, result); their steps stay;
- **long text** (over 200 characters, e.g. prompts): replaced by a text class.

The input node's first item is kept as `case_input`: the case attributes.

### Removed: strands and confirmation with evalcore

The legacy `discover` path (`encode.py`, `discover.py`) is deleted. It encoded every field path
as a strand, ran the discovery modules on one half of the cases and confirmed the best features
with evalcore on the other half. Confirming discovered patterns with evalcore on held-out cases
is the behaviour lost with it (persistent storage spec, open question 2).

### `DiscoveryData` extension

`DiscoveryData` gained `strands` (name -> `Strand(sequences, alphabet, legend)`, aligned with
the units' sequences) and `groups`. `strand(name)` gives the same units with one strand as
`sequences`, so the existing modules run on any strand unchanged. `patterns.parts_of` splits a
single replicate by group parity when groups are given. Adapter discovery passes neither and
behaves as before.

## 9. First result on the invoice testbed (Nov 23, 2026)

Produced with the removed `python -m data.n8n analyse`.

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
