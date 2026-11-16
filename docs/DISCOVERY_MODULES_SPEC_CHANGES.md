# Discovery modules v1: spec change log

This log records every change made to *Discovery modules v1: test specification* (Nov 16, 2026)
while the modules `kmer_assoc` and `gapped_pair`, the discovery loss, the synthetic fixture,
the interface additions IA-1 to IA-7 and the gate were built. It is kept by hand, not in git.
The other change logs point here:

- `docs/DISCOVERY_SPEC_CHANGES.md` (its intro; DI-17 for the calibration data);
- `docs/DATA_SPEC_CHANGES.md`, DS-21 (the data module);
- `docs/API_SPEC_CHANGES.md`, AC-48 (the service);
- `docs/FRONTEND_SPEC_CHANGES.md`, F-3 (the app).

Each entry gives:

- the spec section;
- the original text, quoted exactly ("Was"), where the spec had one;
- the replacement ("Now");
- why it changed;
- the code and tests it affects.

Entries are in six groups:

- **A. Placement and files** (spec 3, 4, 9).
- **B. Interface additions** (spec 2, 5).
- **C. The discovery loss and the fixture** (spec 3, 4).
- **D. The modules** (spec 6, 7).
- **E. Gate and calibration** (spec 8).
- **F. Tests and run times.**

## Status (Nov 16, 2026)

- **Built:** build steps 1 to 8 of section 9: `objectives`, the fixture, IA-1 to IA-7, EC-08,
  both modules, their gate in the harness, E2E-10.
- **Not registered.** Both modules are pending (DM-14): the service offers them only with
  `--discovery-test-modules` until the gate has passed.
- **Not run here:** the calibration suite (NC-01 and NC-02 for both modules on both null data,
  PC-04, PC-05, the cost runs, E2E-10: hours) and the perf tests (OB-12, KA-15, GP-13). Every
  other OB, SY, LA, RD, KA and GP test passes, the slow ones included.

---

## A. Placement and files

### DM-01 Where the code and tests live

- **Section:** 3 ("Synthetic fixture tests/discovery/synth.py"), 9.
- **Now:**
  - **Code:** `src/data/discovery/objectives.py` (section 4), `patterns.py` (what both modules
    share: codes, windows, k-mer matrices, scores, the candidate walk), `kmer_assoc.py`,
    `gapped_pair.py`. The redundancy rule (EC-08) is in `src/data/adapters/utils/discovery.py`
    (DM-07).
  - **Tests:** flat in `test/`, as every other suite:
    - `test/discovery_synth.py` (the fixture) and `test/test_discovery_synth.py` (SY);
    - `test/test_discovery_objectives.py` (OB); BD-05 in `test/test_data_boundary.py`;
    - LA-11 to LA-18 in `test/test_discovery_learned.py`;
    - RD-01 to RD-07 in `test/test_discovery_run.py`;
    - `test/test_discovery_kmer_assoc.py` (KA), `test/test_discovery_gapped_pair.py` (GP);
    - PC-04, PC-05, the mCherry null, the cost runs and E2E-10 in
      `test/test_discovery_calibration.py`.
- **Why:** the repository has no `tests/` folder; its tests import their helpers flat.

### DM-02 A `perf` marker

- **Section:** 4 (OB-12 "marked perf"), 6 (KA-15), 7 (GP-13).
- **Now:** `pyproject.toml` gains the marker `perf` (run time and memory limits). OB-12, KA-15
  and GP-13 carry `perf` and `slow`, so the default run (`-m "not slow"`) skips them; run them
  with `pytest -m perf`.
- **Why:** their limits depend on the machine (DM-20).

---

## B. Interface additions

### DM-03 Any alphabet (IA-1)

- **Section:** 1 ("No hard-coded symbols, codes, frames or alphabets"), 2 (IA-1).
- **Now:** `learned.encode`, `validate_artifact` and `score_artifact` take the alphabet
  (default `ALPHABET`, "ACGT"). An alphabet is 1 to 32 distinct printable ASCII symbols
  (`alphabet_problems`). Symbols are codes 0 .. A-1 in alphabet order; anything else is code A
  (unknown) and is never part of a match. A lower-case letter reads as its upper case only when
  the lower case is not itself in the alphabet. The pipeline still passes "ACGT".
- **Why:** KA-06 and GP-06 run on a 20-letter alphabet; the scorers had ACGT built in.
- **Code:** `utils/learned.py`; `build/discover.py` (`screen` passes `data.alphabet`).
- **Tests:** `test_any_alphabet_scores_like_acgt`, LA-18 on "XY".

### DM-04 `kmer_set` k from 1

- **Section:** 6 ("k_min,k_max int 1..10").
- **Was** (discovery interface spec, `kmer_set`): k 3 .. 12.
- **Now:** k 1 .. 12.
- **Why:** kmer_assoc allows k_min 1, and gapped_pair's a and b have 1 .. 12 symbols; a
  candidate must validate as the artifact it is.
- **Tests:** LA-08 (k 13 is refused), LA-09 (k 1 is valid).

### DM-05 The `gapped_pair` kind (IA-3)

- **Section:** 5.2.
- **Now:** as written, plus:
  - **Fields.** `a`, `b`, `gap_min`, `gap_max`, `modulus`, `residue` and `aggregate` are
    required (`modulus` and `residue` may be null); `window` is optional.
  - **Span.** A window shorter than `len(a) + gap_min + len(b)` gives NaN (SEQ_TOO_SHORT), as
    5.2 says. A match needs a and b wholly inside the window.
- **Code:** `utils/learned.py` (`_pair_problems`, the shift scorer `_pair_rows`).
- **Tests:** LA-11 to LA-18; LA-18 against a naive reference.

### DM-06 Keys and feature names (IA-5)

- **Section:** 2 (IA-5: "Feature names stay [a-z][a-z0-9_]{0,62} via a slug; collisions get
  suffix _2, _3").
- **Now:**
  - `CANONICAL_KEY` is `[!-~]{1,128}` (printable ASCII without whitespace).
  - `feature_names`: the prefix plus the key's slug (lower case; runs of other characters
    become `_`), cut to 63 characters. A name that is taken gets `_2`, `_3`, … in key order.
    This replaces the hash suffix of the discovery interface spec.
- **Why:** as the spec says. With windows and aggregates in the key, slugs become long and
  collisions possible; numbered suffixes keep names readable.
- **Code:** `utils/learned.py`, `build/discover.py` (`feature_names`).
- **Tests:** `test_feature_names_slug_keys_and_number_collisions` (`test_discovery_apply.py`).

### DM-07 EC-08 REDUNDANT (IA-4)

- **Section:** 5.1 ("drop_redundant(values (n_cand,n_units) …, scores (n_cand,), keys, rho
  0.5..1.0, rng) -> list[RedundancyResult(key, kept: bool, of: str|None, abs_rho:
  float|None)]").
- **Now:** as written, plus:
  - **Where.** `drop_redundant`, `RedundancyFilter` and `RedundancyResult` live in
    `data.adapters.utils.discovery`, not in `build/discover.py`. The modules use the same
    filter for `dedupe_rho`, and a module may not import the build package.
  - **Missing values.** ρ is computed on the units where both candidates have a value. The
    ranks are each candidate's own ranks over its finite values (average ranks for ties).
    A candidate without variance on those units correlates with nothing.
  - **Random draw.** The orchestrator's rng is `default_rng([seed, 4, step])`.
  - **Order.** Results are in walk order (score descending, then key).
  - **Run record.** `SchemeRequest.redundancy_rho` (default 0.9, 0.5 .. 1.0) is part of the
    scheme record, so every run id changes. Dropped rows in `candidates.json` gain `of`.
- **Code:** `utils/discovery.py`, `build/discover.py` (`screen` returns the values,
  `drop_redundant_candidates`, `Dropped.of`, `DROP_REASONS`).
- **Service and app:** `redundancy_rho` and the drop reason `REDUNDANT` (AC-48, F-3); `of` is
  not in the API.
- **Tests:** RD-01 to RD-07; DS-02 gains a `redundancy_rho` variant.

### DM-08 `score_description` (IA-2)

- **Section:** 2 (IA-2).
- **Now:** `DiscoveryModuleInfo.score_description` is required, 1 .. 120 characters
  (`info_problems`). Each test double states its score. The app shows it in a run's review
  (F-3).
- **Code:** `utils/discovery.py`, `discovery/testing.py`; the service DTO (AC-48).

---

## C. The discovery loss and the fixture

### DM-09 How `cross_rep_gain` computes (section 4)

- **Section:** 4, rules 1 to 5.
- **Now:** the gain is computed from sums of reads per cell (group × bin), not per unit:
  - **Parts.** Each replicate is a part. With one replicate, its two folds by `unit_ids % 2`
    are the parts, and every ordered pair of parts is scored, as for replicates (rule 2).
  - **Rule 3, both sides.** A model group without training reads uses its units' baseline
    probabilities. A baseline group without training reads uses the part's pooled
    distribution.
  - **`group_gain`.** It takes the cell sums of any batch of groupings, so the modules score
    thousands of groupings at once with the same arithmetic (KA-10, GP-11 check equality to
    `cross_rep_gain` within 1e-9).
- **Why:** the same function for one grouping and for a module's batch, with no copy of the
  formula.
- **Code:** `objectives.py`.

### DM-10 The fixture's effect and `discovery_draft.synthetic`

- **Section:** 3 ("Effects: … add delta*(b/(n_bins-1)) to log propensity of bin b").
- **Now:** `discovery_draft.synthetic` (the calibration data of the discovery interface spec,
  11.2) is `make_dataset` written as a draft's discovery data. Its effect is therefore this
  linear tilt; it used to raise the last bin only. `tables` takes the counts as an array
  (replicates, units, bins).
- **Why:** one generator for the calibration data and the module tests, as section 3 says
  ("extends calibration generator 11.2").
- **Code:** `test/discovery_draft.py`, `test/discovery_synth.py`.
- **Tests:** SY-01 to SY-07. The calibration change is also noted in
  `DISCOVERY_SPEC_CHANGES.md`, DI-17.

### DM-11 The spaced pair is shared

- **Section:** 7 (GP-02), 8 (PC-05 "GP-02 data at 40,000 units delta 0.5").
- **Now:** `discovery_synth.spaced` (whether b follows a at one of the spacings),
  `spaced_pair` (GP-02's data) and `holds_pair` (whether a pair artifact holds a spacing).
  GP-02, GP-03, GP-06 and PC-05 use them.

---

## D. The modules

### DM-12 kmer_assoc

- **Section:** 6.
- **Now:** as written, plus:
  - **Windows** follow `score_artifact`. A window is clipped to the sequence; a unit has
    no value (NaN) only when its clipped window is shorter than k. Windows are generated while
    some unit is at least `offset + k_min` long. KA-14 is read that way: units are left out of
    a window once it holds no k-mer for them.
  - **k_min > k_max** raises `ValueError` in the module, which the orchestrator reports as
    DISCOVERY_MODULE_FAILED. `params_schema` cannot state a relation between two fields.
  - **Keys.** `kmer:<kmer>@<window>#<aggregate>` (IA-5); the label is
    `k-mer <kmer> in <window> (<aggregate>)`.
- **Code:** `discovery/kmer_assoc.py`, `discovery/patterns.py`.

### DM-13 gapped_pair

- **Section:** 7.
- **Now:** as written, plus:
  - **Seeds** must pass the support filter too: a k-mer in fewer than `min_support`
    units, or in all but fewer than that, cannot make a pair that passes it.
  - **Constraints** in order: the blocks, the full range, then each modulus and residue.
  - **Occurrences.** An occurrence of b is looked for only in a's own unit.
  - **Keys.** `gpair:<a>><b>[<gap_min>,<gap_max>](%<m>=<r>)@all#presence`.
- **Code:** `discovery/gapped_pair.py`.

---

## E. Gate and calibration

### DM-14 Registration waits for the gate

- **Section:** 8 ("Registered only when own tests pass, null calibration stays <= alpha with
  it, and it recovers a planted effect through the whole pipeline").
- **Now:** `registry.PENDING_MODULES` holds both modules. They are not in
  `DISCOVERY_MODULES`; the registry offers them only with `testing=True` (the service's
  `--discovery-test-modules`), after the test doubles. Registering one is moving it from
  `PENDING_MODULES` to `DISCOVERY_MODULES` once its gate has passed.
- **Code:** `discovery/registry.py`.
- **Tests:** API-01 lists five modules with the test modules on.

### DM-15 The mCherry null

- **Section:** 8 ("NC-01 and NC-02 with the module on synthetic null and mCherry null").
- **Now:**
  - **Data.** The mCherry library (`tmp/gse114002_mcherry`, GEO GSE114002, not in the
    repository) through the stored adapter `mpra_polysome_stored`, as a draft's discovery
    data. The manifest is used with `structure = "none"` (no folding) and its `max_units`
    (20,000).
  - **The null.** Per seed, one permutation of the set of leaders relabels the rows of both
    replicates. Each profile keeps its pairing across replicates but loses its sequence.
  - **Skipped** when the data are absent.
- **Tests:** NC-01 and NC-02 are parametrised by module and null data:
  - every registered module, both pattern modules and the planted oracle on synthetic data;
  - both pattern modules on mCherry.

  `test_mcherry_null_keeps_profile_pairs_and_moves_leaders` checks the permutation.

### DM-16 The certification record per null data

- **Section:** 8 ("harness writes certification.json for exact version: adaptive").
- **Was** (discovery interface spec, 11.4): `{module: {version: {scheme: {passed, p_hat, ci,
  n_runs, commit, date}}}}`.
- **Now:** `{module: {version: {scheme: {passed, data, commit, date}}}}`, where `data` is
  `{null data: {passed, p_hat, ci, n_runs}}` for each null data the scheme ran on. `passed`
  means calibrated on each of them. The registry still reads only `passed`.
- **Why:** a module's gate needs both nulls; one rate over both would hide a failure on one.
- **Code:** `test_discovery_calibration.py` (`certification_record`), `registry.py`
  (docstring).
- **Tests:** `test_certification_record_merges`.

### DM-17 PC-04, PC-05 and the cost runs

- **Section:** 8.
- **Now:**
  - **PC-04 and PC-05** count a run as a hit when a candidate whose artifact is the planted
    pattern is STRONG and its feature RECOVERABLE. PC-04's pattern is `kmer_set` CTGACG, in
    any window or aggregate. PC-05's is `holds_pair(ACG, TTA, 7)`. The harness keeps each
    applied candidate's artifact (`Outcome.artifacts`), and PC-01 and PC-02 now use the same
    check.
  - **Cost.** One adaptive run with the defaults on every mCherry leader (`max_units = 0`).
    `max_seconds_per_call` is set to the whole limit (60 or 120 minutes), so the default 600 s
    per call does not stop it first.
- **Code:** `test_discovery_calibration.py` (`DraftOf`, `demo_draft`, `mcherry_draft`,
  `power`).

### DM-18 E2E-10

- **Section:** 8 ("E2E-10: upload mCherry to a draft, run kmer_assoc defaults, apply all
  STRONG, validate, publish, analyse a second dataset with the adapter").
- **Now:** as written, in Python (`test_e2e10_kmer_assoc_on_mcherry`), with one change: the
  "second dataset" is the mCherry library again, as no other dataset is at hand. The overlap
  is the run's training units, which I-1 excludes from the analysis. The test prints the
  overlap and the verdicts. It fails if no candidate is STRONG.

---

## F. Tests and run times

### DM-19 Test data sizes and determinism

- **Section:** 6 ("KA tests (10,000 units …)"), 7 ("GP tests (as 6.3, k=3)").
- **Now:**
  - **Recovery tests** (KA-02 to KA-06, KA-08, KA-09, KA-13; GP-02 to GP-06, GP-08, GP-09)
    use 10,000 units and are marked slow.
  - **Contract tests** (KA-10 to KA-12, KA-14; GP-10 to GP-12) use 2,000 units with
    `min_support` 20, so they run in the default suite.
  - **KA-05** plants an 8-mer (CTGACGTA) with `k_min = k_max = 8`. A 6-mer occurs by chance
    in more than 100 of 10,000 units of 50 .. 200 symbols, so "min_support 100 -> not
    returned" could not hold for it.
  - **KA-08 and GP-08** compare everything except the `seconds` diagnostic, which is a wall
    time.
  - **OB-10** uses counts split 90/10 and a group without reads in replicate 0; OB-09's
    groups are `arange(100) // 2 % 2`, so the folds do not coincide with the groups.

### DM-20 Run times measured here

- **Section:** 4 (OB-12 "<50 ms"), 6 (KA-15), 7 (GP-13); M-4 ("runtime targets first
  estimates").
- **Now:** unchanged targets. On this machine, which was under load (a numpy sum of 1.2
  million integers took about 12 ms):
  - **OB-12:** 100 to 147 ms (target 50 ms).
  - **kmer_assoc:** 2.4 to 5.6 s on 10,000 units with the defaults.
  - **gapped_pair:** about 11 s on 10,000 units with the defaults.

  KA-15 and GP-13 (40,000 units) were not run.
