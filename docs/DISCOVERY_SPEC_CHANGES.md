# Feature discovery interface: spec change log

This log records every change made to *Feature discovery interface: specification for TDD*
(Nov 15, 2026) while the discovery interface, its test doubles, the calibration harness and the
editor's Discovery panel were built. It is kept by hand, not in git. The other change logs point
here:

- `docs/DATA_SPEC_CHANGES.md`, DS-20 (the data module);
- `docs/API_SPEC_CHANGES.md`, AC-47 (the service);
- `docs/SPEC_CHANGES.md`, SC-45 (CR-1 in the core);
- `docs/FRONTEND_SPEC_CHANGES.md`, group F (the app).

The first discovery modules, `kmer_assoc` and `gapped_pair`, are specified separately
(*Discovery modules v1: test specification*, Nov 16, 2026); their log is
`docs/DISCOVERY_MODULES_SPEC_CHANGES.md` (DM-xx). It changes this spec's interface in places:
any alphabet (DM-03), `kmer_set` k from 1 (DM-04), keys and feature names (DM-06), EC-08
(DM-07), `score_description` (DM-08), the calibration data (DM-10) and the certification record
(DM-16).

Each entry gives:

- the spec section;
- the original text, quoted exactly ("Was"), where the spec had one;
- the replacement ("Now");
- why it changed;
- the code and tests it affects.

Entries are in six groups:

- **A. Placement and files** (spec 2, 5, 6).
- **B. Orchestration and validation** (spec 7, 8).
- **C. Service** (spec 9).
- **D. Frontend** (spec 10).
- **E. Calibration** (spec 11).
- **F. Tests** (spec 12).

## Status (Nov 15, 2026)

- **Built:** build steps 1 to 8 of section 12.2.
- **Calibration:** the harness is complete; the full NC and PC suite (hours) has not been run.
  Its smoke test passes, and `src/data/discovery/certification.json` is written only by a
  full run (DI-18).
- **E2E-09** is written but was not run here: it needs the service on port 8765 started with
  `--discovery-test-modules` (DI-16).

---

## A. Placement and files

### DI-01 Package layout and test files

- **Section:** 2.1, 12.1.
- **Was:** "`jobs/discover.py      # 'discover' job kind, runs build.discover.run_discovery in the
  worker`", "`tests/ calibration/  # NC-*, PC-* (slow, marked)`", and per-group files under
  `tests/adapters/...`.
- **Now:**
  - `service.jobs` stays one module. The job kind is `BuilderJobs.discover` in
    `src/service/jobs.py`, and the worker task `"discover"` is in `src/service/runner.py`.
  - The tests are flat in `test/`, as the rest of the suite:

    | File | Groups |
    |---|---|
    | `test_discovery_learned.py` | LA, UN, SR, BD |
    | `test_discovery_run.py` | OR, EC, ST, DS |
    | `test_discovery_apply.py` | AP, VD, LD |
    | `test_core_missing.py` | CO-01 |
    | `test_discovery_api.py` | API |
    | `test_discovery_calibration.py` | NC, PC (markers `calibration`, `slow`) |

  - Shared helpers: `test/discovery_draft.py` (the demo draft `disc_demo`, its data, the
    calibration data).
- **Why:** the repository has one `test/` folder and one jobs module; a package for one class
  adds nothing.

### DI-02 Where discovery data and runs live

- **Section:** 6.1, 2.3 step 2, 8.3.
- **Was:** "`discovery_data/**` | upload endpoint | no (replace via upload) | no", runs in
  "`learned/_runs/<run_id>/`", and "Unapplied run folders are deleted on publish and when
  another run is applied."
- **Now:**
  - The discovery data and every run live outside the definition folder, in
    `<drafts>/<id>.discovery/`:
    - `data/**`: the discovery data, and `data.json`, its summary;
    - `runs/<run_id>/{candidates.json, run.json, units.u64}`: every complete run.
  - The definition holds only what is applied: `learned/<feature>.json` and
    `learned/_runs/<run_id>/{units.u64, run.json}` of the applied run.
  - `apply_run` copies the run's `units.u64` and `run.json` into `learned/_runs/` and deletes
    the other runs. Publishing has nothing to prune.
  - File API writes and deletes under `learned/**` and `discovery_data/**` are still refused
    with 409 `FILE_OWNED_BY_DISCOVERY`. Reading a `learned/` file through the file API is
    refused too (409, the existing guard for non-editable paths).
  - Deleting a draft deletes its `.discovery` folder.
- **Why:** the definition folder is what is hashed, exported and published. Keeping data and
  unapplied runs outside it means no pruning step can forget a file, and a large upload never
  touches `definition_hash`.
- **Code:** `build/drafts.py` (`discovery_dir`, `data_dir`, `OWNED`), `build/discover.py`
  (`runs_dir`, `apply_run`), `utils/definition.py` (`TOP_LEVEL` gains `learned`).

### DI-03 The YAML of discovered entries

- **Section:** 6.2, open point O-8.
- **Was:** "`source: learned` / `learned: {file: learned/disc_kmer_ctgac.json}`", and a catalog
  entry with "`id`", "`feature`" and "`family: discovered/r_3f9c0a1b2d4e`".
- **Now:** the entries follow the implemented schema (`utils/spec.py`), as O-8 asked:

  ```yaml
  features:
    - name: disc_kmer_ctgac
      role: hypothesis
      source:
        learned: {file: learned/disc_kmer_ctgac.json, of: seq}
      encode: {continuous: {standardize: true}}
      doc: k-mer CTGAC (discovered, STRONG)
      cross_with_position: true
      origin: {run: r_…, key: "kmer:CTGAC", status: STRONG}
  catalog:
    - name: DISC_KMER_CTGAC
      components: [disc_kmer_ctgac]
      description: k-mer CTGAC (discovered, STRONG)
      plant: {trend: {}}
      origin: {run: r_…, key: "kmer:CTGAC", status: STRONG}
  ```

  - `learned` is a source kind like the others, with `of`, the unit field of the sequences.
  - `origin` is an optional key on features and catalog entries.
  - There is no `family`: `origin.run` names the family (O-5).
  - The `discovery:` block is as in 6.2, plus `sequence_field` (DI-06).
- **Why:** O-8; one source syntax for every feature.

### DI-04 Ownership in the editor

- **Section:** 6.3, 10.3.
- **Was:** "saved, then V-14 problem `DISCOVERED_ENTRY_MODIFIED`, blocking publish" and "owned
  entries … open read-only in the YAML outline".
- **Now:** both hold:
  - the editor refuses typing inside the lines of a discovered entry (DI-15);
  - an edit made elsewhere (another editor, the file API) is saved and gets V-14.

### DI-05 Unit ids, alphabet and the data a module receives

- **Section:** 4.3, 5.3.
- **Now** (the spec left these open):
  - The unit key is `UnitRecord.id`; `unit_id64` is as in 5.3.
  - `DiscoveryData` comes from the draft's read, units and count_tables stages (densified,
    empty units dropped), with independent replicates only and the main channel.
  - The alphabet is `ACGT`.
  - The data-contract hash is the sha256 of the canonical JSON of `inputs`, `units`,
    `channels`, `drop_reasons` and the params declarations, plus every logic file when a
    Starlark drop rule exists.
- **Code:** `utils/discovered.py` (`data_contract_hash`), `build/discover.py` (`build_data`).

---

## B. Orchestration and validation

### DI-06 The request: `sequence_field`

- **Section:** 7.1, 7.3 step 3.
- **Now:**
  - `DiscoveryRequest.sequence_field: str | None = None` names the unit field that holds the
    sequences; `None` means the counts input's `unit_field`.
  - The `run_id` identity also includes the resolved `sequence_field` and the minimum
    subsample size (DI-07).
- **Why:** a draft may have several unit fields, and the run must say which one it read.

### DI-07 The minimum subsample size

- **Section:** 7.2 ("each subsample must hold ≥ 1,000 units, else that step is skipped").
- **Now:**
  - The minimum is `MIN_SUBSAMPLE_UNITS = 1000`, a keyword argument of `run_discovery` (the
    tests use smaller data).
  - Steps whose subsamples would be smaller are skipped, as the spec says.
  - The step at `cap` may not be skipped: if its subsamples are too small, the `check` stage
    fails with `PARAMS_INVALID`.
  - `SATURATED` needs a non-empty reference set.
- **Why:** a run whose every step is skipped would return nothing.
- **Consequence:** with the default scheme (cap 0.5, subsample 0.5), a run needs at least
  4,000 discovery units.

### DI-08 Auto-apply runs in the job, after the worker

- **Section:** 7.3 step 5 ("If `apply == 'auto'`, call `apply_run` with `auto_selection`").
- **Now:** `run_discovery` never applies. The service's discover job calls `apply_run` in the
  job thread after the worker, with its own stage `apply`. A failed apply emits the stage
  `FAILED`, then `job.error`, and the job ends `FAILED`. The run stays and can be applied by
  hand.
- **Why:** the worker must not write `adapter.yaml` while the user may be editing it; the job
  thread takes the draft lock.

### DI-09 Strength is measured for every scheme

- **Section:** 7.2 ("For `blind` the schedule is ignored … For `insample`: one step with all
  units, strength still measured.").
- **Now:** blind and insample record one step of every unit (`cap` and `schedule` 1 in the
  run record), and strength is measured for blind too.
- **Why:** the review shows STRONG and WEAK for every run.

### DI-10 The YAML is edited in place

- **Section:** 7.5.
- **Now:** `apply_run` and `clear_discovery` edit `adapter.yaml` by node positions
  (`yaml.compose`):
  - they remove the owned items' line spans and append the new items;
  - an empty flow list (`features: []`) is replaced;
  - a non-empty flow list is refused with 422 `YAML_NOT_EDITABLE` (a new code).
- **Why:** I-5 asks for hand-written entries byte-identical; rewriting the document would lose
  comments and formatting.

### DI-11 Validation and conformance

- **Section:** 8.1, 8.2, 5.4.
- **Now:**
  - V-10 to V-16 are `utils.discovered.definition_problems`, called by the fast checks and by
    `SpecAdapter.from_definition`. Their problems carry no `location` (as the other fast
    checks, AC-46).
  - CF-08 is a conformance check. CF-09 is the warning `FIXTURE_ALL_DROPPED`, not a check.
  - `FeatureSet` is unchanged. The loader keeps the dropped counts (`SpecAdapter.learned_dropped`)
    and the overlap with the training units (`discovery_overlap`) from `Feature.missing`.
  - A learned feature's units without a value carry `USED_FOR_DISCOVERY` or `SEQ_TOO_SHORT`
    (`utils.learned`); the drop reasons gain `USED_FOR_DISCOVERY`.

---

## C. Service

### DI-12 Endpoints, codes and job events

- **Section:** 9.1 to 9.4.
- **Now:**
  - **JOB_ACTIVE** (409) is used by the discovery endpoints only: discover, the data PUT and
    DELETE, apply and clear are refused while any job of the draft runs. Validate and draft
    delete keep their 409 `CONFLICT`.
  - **Statuses** of a `DiscoveryError`, as 9.3: 409 for `DISCOVERY_DATA_MISSING`,
    `DATA_STAGES_INVALID`, `RUN_STALE`, `FILE_OWNED_BY_DISCOVERY`; 404 `RUN_NOT_FOUND`; 413
    `PAYLOAD_TOO_LARGE`; 500 `DISCOVERY_MODULE_FAILED`; 422 otherwise (`YAML_NOT_EDITABLE`
    included). `BudgetExceeded` is 422 `DISCOVERY_BUDGET_EXCEEDED`, and a discover job's wall
    limit becomes that code too.
  - **Synchronous checks.** The handler checks the request (`check_request`) before it starts
    the job, so a bad request is a 4xx, not a failed job. `insample` is refused in the handler
    (`SCHEME_NOT_ALLOWED`).
  - **Limits.** Wall limit as 9.2; the CPU limit is at least the wall limit.
  - **`SCHEME_NOT_CERTIFIED`** cannot occur yet: every module may run adaptive and blind (the
    latter if it never sees profiles), and no other scheme exists.
  - **`stage.finished`.** `stage` is any string; the event carries optional `run_id`,
    `fraction`, `n_units`, `n_candidates` and `n_strong`.
- **Config and CLI:** `discovery_max_mb` (default 4096, `--discovery-max-mb`) and
  `discovery_test_modules` (`--discovery-test-modules`, DI-13).

### DI-13 The module registry

- **Section:** 2.1 (`DISCOVERY_MODULES`), 11.4.
- **Now:**
  - The production registry is empty.
  - `--discovery-test-modules` offers the test doubles as `test_fixed`, `test_random_kmer` and
    `test_planted_oracle`.
  - `certified_schemes` lists only schemes beyond `adaptive`, `blind` and `insample`
    (`RULE_SCHEMES`), as 4.1 describes them.

### DI-14 `JobRef.kind` (addition beyond the spec)

- **Section:** 9.2 ("`DraftInfo.active_job` (BA-1) shows it, so the existing editor blocks
  conflicting actions").
- **Now:** `JobRef` gains `kind: "validate" | "discover"`, in every response that returns one
  (the 202 of validate and discover, and `DraftInfo.active_job`).
- **Why:** the editor follows a validation and a discovery differently (which panel, which
  caches to refresh, when the job has ended). Without the kind it cannot tell a reloaded
  page's running job apart.
- **BA-6:** there is no `FeatureDecl` DTO. The app reads ownership from `adapter.yaml` itself
  (`domain/adapterYaml.ts`), so nothing was added.

---

## D. Frontend

### DI-15 The panel, the mode and discovered entries

- **Section:** 10.2, 10.3.
- **Now:**
  - **`isOwned(entry)`:** an entry with `origin`, or a feature with a `learned` source (an
    edited entry that lost its `origin` still counts).
  - **`selectionValid`:** on success it also returns the keys the selection takes, in order;
    the panel uses them for the multiple-testing cost text.
  - **`discoveryStatus`:** the first that holds of RUNNING, STALE (the applied run, else the
    newest), APPLIED, NONE or NO_DATA (no data; NO_DATA when runs remain), READY or PROPOSED.
  - **Hypotheses mode:** radio buttons above the outline's features, kept in `?hypotheses=`
    (default `both`). Manual hides the Discovery tab.
  - **Read-only entries:** the editor refuses typing inside a discovered entry's lines; they
    are shaded and say why on hover.
  - **Lazy:** the panel mounts only when its tab is open; it ships in the builder chunk (the
    entry chunk stays free of it, SB-05).
  - **Run form:** module, params form, scheme and seed. The other scheme settings use the
    request defaults (DI-07: at least 4,000 units).
  - **Stale banner:** above the editor while the applied run is stale. Run again repeats the
    run's module, params, scheme and sequence field (`rerunRequest`); a blind run leaves cap
    and schedule to the defaults, and `max_candidates` is the default (the review does not
    record it).
  - **Validation report:** the features table gains `dropped`, and the facts gain the
    discovery overlap.
  - **Validate button:** shows "Validating…" only for a validation, not for a discovery job.
- **Code:** `domain/discovery.ts`, `domain/adapterYaml.ts` (`owned` spans),
  `screens/builder/DiscoveryPanel.tsx`, `FolderUpload.tsx` (shared with the fixture upload),
  `ui/CodeEditor.tsx` (`locked` lines), `ui/DataTable.tsx` (row checkboxes).

### DI-16 E2E-09

- **Section:** 10.4 ("E2E-09 (upload → run with `FixedDiscoveryModule` → apply → validate →
  publish)").
- **Now:** `e2e/discovery.spec.ts` uploads the fixture and the discovery data, applies, validates
  and publishes in the app. The run itself is started through the API with cap 0.8 and
  subsample 0.8, because the demo's 1,700 units are too few for the panel's default scheme
  (DI-07). The test skips unless the service offers `test_fixed`.

---

## E. Calibration

### DI-17 What the harness runs

- **Section:** 11.2, 11.3.
- **Now:**
  - **Data:** synthetic (`discovery_draft.synthetic`, as 11.2 describes it). Since the
    discovery modules spec, its effect is a linear tilt over the bins (DM-10), and the
    pattern modules also run on a real-data null, the mCherry library with its leaders
    permuted (O-4; DM-15).
  - **R and n_perm** as the spec: 50 seeds per module and scheme for NC, 20 for PC-01,
    n_perm = 199, α = 0.05, 20,000 units.
  - **Evaluation:** each run applies `TopN(10, include_weak=True)` through `apply_run` and
    judges the applied features through the draft's own adapter, so the exclusion rule is
    the product's. Blind judges every unit.
  - **`insample`** (the positive control) is judged on the units discovery used: the harness
    empties the run's training-unit file and bypasses V-10 to V-16 for that one evaluation.
  - **PC-02** reports power and consumed fraction; it asserts nothing, as the spec says.
  - **NC-02** splits by stop reason and checks each stop reason that occurred; one that never
    occurred is not checked.

### DI-18 Where the suite lives

- `test/test_discovery_calibration.py`, markers `calibration` and `slow`; run it with
  `pytest -m calibration` (hours).
- `test_certification_record` (last) writes `src/data/discovery/certification.json`; it merges
  into the existing record (tested by `test_certification_record_merges`, fast).
- `test_harness_smoke` (slow) runs the same path on small data.

---

## F. Tests

### DI-19 Notes

- **CO-01** is `test/test_core_missing.py`; CR-1 is logged as SC-45.
- **Frontend fixtures:** `npm run fixtures` captures the discovery responses into
  `frontend/test/fixtures/tiny_discovery/` from the demo draft in
  `frontend/test/data/tiny_discovery/` (written by `python test/discovery_draft.py
  frontend/test/data/tiny_discovery`). The service must run with `--discovery-test-modules`.
- **The fake** (`frontend/test/fake-service.ts`) gains `discoveryDemo()`,
  `setDiscoveryModules`, `scriptDiscoveryRun` and `makeDiscoveryStale`. DC-04 checks that its
  discovery state equals the captured one.
