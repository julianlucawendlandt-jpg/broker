# Core test suite

Tests for the `core` package (`src/core`), written test-first from *Recoverability core: test
specification for TDD*. One file per module, named after the spec's test IDs
(`test_b03_…` is B-03).

## Running

```bash
pytest                      # fast tests (statistical and acceptance tests deselected)
pytest -m slow              # only the statistical and acceptance tests
pytest -m ""                # everything
pytest test/test_binning.py # one module while building it
```

Until a module exists, its test file fails at import with `No module named 'core'`. Build bottom-up
(types → rng → numerics → binning → …) and run each module's file as you go.

## Layout

| File | Content |
| --- | --- |
| `inputs.py` | Tiny, Synthetic(δ, N, U, R, β, seed), TwoRate, and `spec()`; NumPy only, never `core.simulate` |
| `checks.py` | Chi-square goodness of fit (cells merged to expected ≥ 5, pass at p ≥ 1e-5) |
| `test_<module>.py` | One file per core module, plus `test_acceptance.py` |

## API choices the tests pin where the spec is silent

The spec names units and their inputs. These details are fixed here and can be changed in
one place (mostly `inputs.py`) if the implementation prefers otherwise.

- **Enumerated values are upper-case strings, exactly as the spec writes them.** Examples: `"INDEPENDENT"`, `"BINARY"`, `"RAN"`, `"SKIPPED"`, `"TRUE"` and `"NA"` for `transfer_consistent`, `"RECOVERABLE"`. A `StrEnum` compares equal to these.
- **All exceptions live in `core.types`.** That covers `InvalidDataset` (with `.violations`), `InvalidSpec`, `MissingFeature`, `PseudoReplicate`, `TooFewReplicates` and `NoCrossPair`.
- **`ReplicatedCounts` fields are those of the spec, as keyword arguments.** It also has `n_independent`, `has_strata`, `has_hypotheses`, `content_hash`, `to_bytes()` and `from_bytes()`. `Feature(kind, values, levels=None, k=None)`.
- **`Design(R, m=None, N=None)`.** `N` is a fixed depth and `m` is a multiplier on the template depth.
- **Shapes of intermediate results:**
  - `BinMap` has `.bin_of[unit]` and `.widths[unit]`.
  - `FoldAssignment` has `.fold_of[group]` and `.n_folds`.
  - `View` has `.replicate` and `.unit_ids`.
  - `FittedModel.logprob(view)` returns `(ll, n)`, two mappings keyed by unit id.
  - `FitCache` counts `.hits` and `.misses`.
- **Dispersion.**
  - `PairCounts` has `.unit`, `.replicate_a` and `.replicate_b`.
  - `collect_pairs(..., replicates=None)` takes the replicates to pair (the spec's "a pseudo replicate is requested").
- **Transfer.**
  - `transfer.pairs` yields `(train, test)` tuples.
  - `UnitGain` has `.unit`, `.fold`, `.gain` and `.reads`.
  - `consistency(ci_rw, cross_pair_g_rw_values)`.
- **Nulls.** `permutation_groups(ds, None)` means stratum NONE.
- **Power.** `power.estimate` keywords for the spec's "…" are `baseline`, `candidate` (the models scored inside each simulated transfer), `n_folds`, `bin_map` and `min_total`.
- **Forecast.** `power_from(dist, alpha)` returns `(c, power)`. `information(p, h, Z, N)` takes `Z = None` for no baseline columns.
- **Resolution.**
  - `residuals` takes and returns mappings keyed by unit.
  - `ResolutionResult.effective_width[fraction]`, with NONE written as `None`.
  - A curve is a list of `(w, r, ci_lo, ci_hi)`.
- **Identifiability.**
  - `Channel(name, kind, fn, depth)`; `models.Mechanistic(fn, theta0, prior_sd)`, with `fn` returning occupancy logits.
  - `analyse(model, theta, N, channels, candidates, contrasts, se_max)`, where `contrasts` is a dict.
- **Planner.**
  - Tasks are keyed `(task, hypothesis)`, with hypothesis `None` for T1, T2, T3 and T8.
  - `Plan` is a dataclass with `.nodes` (in execution order) and `.edges` (`(dependency, dependant)` pairs).
  - Precondition entries have `.action` and `.reason`.
  - `ResultSet.outcomes[(task, h)]` is a `TaskOutcome`.
- **Verdict.** `Verdict.evidence` is a mapping (AC-04 reads `evidence["beta"]`). A hypothesis maps to an `IdentifiabilityResult` entry by name (`contrast_se[h]`).
- **R-03 canonical encoding.** `blake2b(json.dumps(list(keys), separators=(",", ":"), ensure_ascii=False).encode(), digest_size=8)`, read as a little-endian integer. The reference value in `test_rng.py` pins this choice.

## Spec issues found while writing the tests

1. **RS-04.** It claims r = 1 at every width on Tiny. But Tiny's R1 residuals are all zero for w ≥ 2 (RS-03), so r is NaN there. The test uses Synthetic, which has non-zero residuals at every width.
2. **ID-06.** It calls the contrast a − b WEAKLY_IDENTIFIED. But `classify` labels a whole model, and occupancy alone keeps the null direction a + b at any depth, so the model is NON_IDENTIFIABLE. The test checks the contrast SE values, then checks the class on the model reparameterised by d = a − b.
3. **AC-05.** The spec does not define how a hypothesis maps to a mechanistic parameter, or where candidate channels come from. The test assumes a mechanistic reference `{"model", "parameters", "channels", "candidates"}` and maps by name.
4. **V-01 case a.** Whether modifiers such as POWER_UNKNOWN may attach to NOT_EVALUATED is open. Only the label and reason are asserted.
5. **TR-04.** The printed G_rw (−0.065368730) is the rounded closed form (8 ln 3 − 14 ln 2)/14. The test checks the closed form to 1e-12 and the printed value to its 9 decimals.
