# Adapter builder backend: spec change log

This log records every change made to *Adapter builder backend: specification for TDD* (Nov 14,
2026) while stored adapters (`src/data/adapters/utils`, `load`, `build`), their worker isolation
and the builder API were built. It is kept by hand, not in git. The data and API change logs
point here:

- `docs/DATA_SPEC_CHANGES.md`, DS-19;
- `docs/API_SPEC_CHANGES.md`, AC-45;
- `docs/FRONTEND_SPEC_CHANGES.md`, B-10 (the regenerated client and fixtures).

The core is unchanged.

Feature discovery (`docs/DISCOVERY_SPEC_CHANGES.md`) extends stored adapters: `learned/` is a
top-level folder of a definition and enters `definition_hash`, a feature may have a `learned`
source, features and catalog entries may carry `origin`, and drafts gain discovery data and
runs beside their folder (DI-02, DI-03).

Each entry gives:

- the spec section;
- the original text, quoted exactly ("Was"), where the spec had one;
- the replacement ("Now");
- why it changed;
- the code and tests it affects.

Entries are in three groups:

- **A. Corrections.** The spec was wrong, contradicted other specs, or could not be built as
  written.
- **B. Additions.** The spec was silent or ambiguous, and a rule is added.
- **C. Test suite.**

## Status (Nov 14, 2026)

- **Code.**

  | Package | Modules |
  | --- | --- |
  | `data.adapters.utils` | `spec`, `definition`, `starlark_rt` (the only importer of `starlark`), `builtins`, `tables`, `errors` |
  | `data.adapters.load` | `adapter` (`SpecAdapter`), `repository` (`AdapterRepository`) |
  | `data.adapters.build` | `drafts`, `validate`, `preview`, `publish` |
  | changed in `data` | `adapters.base` (registry), `adapters.mpra` (helpers moved out), `contracts`, `featurekit`, `manifest`, `assemble`, `conformance`, `pipeline`, `store`, `export` |
  | changed in `service` | `config`, `errors`, `models`, `convert`, `registry`, `runner`, `jobs`, `app`, `__main__` |

  The stored copy of MPRA is `test/stored/mpra_polysome_stored/1.0.0/`.
- **Dependencies.** Extra `stored`: `starlark-pyo3` 2026.1.3 and `pyyaml` 6. Extra `service`:
  `psutil` 7. `requirements.txt` is regenerated with `--extra stored`. `adapter_store/` is in
  `.gitignore`.
- **Tests.** Every test of section 10 is implemented:
  - `test/test_stored_spec.py`: SS-01 to SS-08, SR-01 to SR-07 and SR-09;
  - `test/test_stored_adapter.py`: DA-01 to DA-08, DA-10, ST-01 to ST-09, AC-01;
  - `test/test_stored_service.py`: SB-01 to SB-06, SR-08, AP-01 to AP-09, AC-02;
  - DA-09 is the unchanged MPRA suite, `test/test_data_mpra.py`.

  The fast tests pass, and so does AC-01 on the 20 000-leader mCherry sample (slow, 9 min).

## A. Corrections

### AB-01 `AdapterSpec` is frozen dataclasses, not Pydantic

- **Section 2 (table), 3.2.**
- **Was:** "`AdapterSpec` Pydantic models"; "validated by the Pydantic model `AdapterSpec`
  (`extra="forbid"` everywhere)".
- **Now:** `AdapterSpec` and its parts are frozen dataclasses. `utils.spec.parse` validates
  them with its own checker, which reports every problem with its YAML path. Unknown keys are
  errors everywhere, as with `extra="forbid"`.
- **Why:** the data module must not import the service's web libraries (data spec CT-03, checked
  by `test_data_boundary.py`).
- **Details:**
  - A key the YAML omits is `None` in the model. `to_data` therefore gives back exactly the YAML
    data (SS-01), and the consumers apply the defaults.
  - A tagged choice (`{hash: {...}}`, `{param: name}`, `flag`) is a class with a `KEY`.
  - Safe loading (V-01) also refuses merge keys (`<<`) and duplicate keys, and caps the loaded
    document at 1 000 000 nodes with aliases expanded.

### AB-02 Hooks are called directly, not through a driver snippet

- **Section 4.1, `call_batch`; open point 1 of section 11.**
- **Was:** "Implemented by assigning `__in = args` in a fresh child module and evaluating the
  fixed driver `__out = [FN(x) for x in __in]`".
- **Now:** `call_batch` calls the function on the frozen module (`FrozenModule.call`), once per
  element. The name check stays: `^[A-Za-z_][A-Za-z0-9_]*$` and a member of `functions`, before
  anything runs (SR-07).
- **Why:** the binding offers direct calls; the spec's open point asks to switch to them. No
  text is evaluated at call time at all.
- **Signature:** `call_batch(fn, args, ids=None, arity=1)`.
  - `ids` names the unit of each element, so a `TYPE` or `CONTRACT` error names the unit id
    (section 9.3).
  - `arity=2` unpacks each element as the drop hook's `(unit, reads)`.

### AB-03 `getattr`, `hasattr` and `dir` are removed; names and arity come from the source

- **Section 4.1; SR-03.**
- **Was:** "globals = standard Starlark globals + host builtins (§4.3) + `PARAMS`"; SR-03
  expects `getattr` to "fail as undefined names".
- **Now:**
  - `load_logic` refuses a reference to `getattr`, `hasattr` or `dir` statically, with the same
    message as an undefined name ("Variable `getattr` not found", kind `SYNTAX`).
  - The binding exposes neither a module's names nor a function's parameters. `load_logic`
    therefore reads the top-level `def`s and their parameters with Python's `ast` module, which
    parses but never runs the source. Valid Starlark is valid Python syntax.
- **Why:** these three are standard Starlark globals, so the spec's globals would define them
  and SR-03 could not pass. They are also the only reflective builtins.

### AB-07 Drop reasons: any upper-case code

- **Section 3.2, `drop_reasons`; data spec DC-04.**
- **Was (DC-04):** a `Drop` reason must be one of `contracts.DROP_REASONS`.
- **Now:** a `Drop` reason is any upper-case code `[A-Z][A-Z0-9_]*` (`contracts.REASON`).
  `DROP_REASONS` stays as the list of the built-in adapters' and the framework's reasons.
- **Why:** a stored adapter declares its own reasons (`drop_reasons`). V-04 already checks that
  a drop rule uses a declared reason, and the drop hook's contract checks every returned reason.
- **Tests:** `test_data_layer01.py` (DC-04 updated), DA-05.

### AB-10 Starlark hooks run through an injected caller; logic loads on first use

- **Sections 5 and 6.**
- **Was:** "`SpecAdapter.from_definition(defn: StoredDefinition)`, which parses the spec
  (`utils.spec`) and loads the logic (`utils.starlark_rt`)"; plants: "`starlark` calls the plant
  hook in the worker and scales the result".
- **Now:**
  - `from_definition(definition, *, reserved=(), hooks=None)` parses and checks the spec (V-01 to
    V-05) only.
  - Every hook call goes through `hooks`, a `HookCaller`. The default, `local_hooks`, loads the
    logic on the first call (cached per definition, hash and params, at most 8 modules) and runs
    it in the calling process. V-07 runs at that load.
  - The service passes `service.jobs.isolated_hooks(limits)`. It runs each batch in a worker, as
    the task `hooks`, which first checks that the definition still has its hash.
- **Why:**
  - A plant runs inside the core's analysis, in the service's run executor, long after the
    build. It cannot run there in-process (section 6: "the service process never loads
    Starlark").
  - `data.adapters` must not know about processes (section 2). An injected caller keeps that.
  - The service never needs to load logic just to list or register adapters.
- **Code:** `load.adapter` (`HookCaller`, `local_hooks`, `load_module`), `base.use_store(home,
  hooks)`, `service.jobs.isolated_hooks`, `service.runner.hooks_task`.

### AB-11 A worker build returns the dataset and QC; the service re-derives the catalog

- **Section 6, "What runs where".**
- **Was:** "`assemble.build` with a stored adapter: all six stages, contract checks, QC | Worker;
  returns the `BuildResult`".
- **Now:** the task `build` returns `(dataset, qc)`. The service rebuilds the `BuildResult`
  with `store.with_catalog(ds, qc, name, version)`. That function asks the adapter for its
  catalog, as `store.load` does for a cached build.
- **Why:** a catalog holds plants, which are closures and do not pickle.
- **Code:** `service.runner.build_task`, `data.store.with_catalog` (used by `store.load` too),
  the dataset registration in `service.app`.

### AB-12 `SpecRaw` is keyed by unit id; annotations are joined in

- **Section 5.1, `SpecRaw`.**
- **Was:** "`{units: {key: fields}, totals: {replicate: {key: reads}}, independent,
  n_positions, annotations}`; ... a key missing from an annotation table leaves its fields
  `None`".
- **Now:** `SpecRaw(units, totals, independent, n_positions)`:
  - `units` maps the unit id to its fields: the unit key under `unit_field`, plus every
    annotation field.
  - `totals` maps a replicate to `{unit id: reads}`.
  - There is no separate `annotations` field.
- **Annotation values:** text as read; an empty cell stays `""`; a key missing from the table
  gives `None`.
- **Why:**
  - Every later stage works by unit id.
  - Joining once in `read` gives hooks, `window` and the unit rules one view of a unit.

### AB-16 Publishing and importing

- **Sections 7.1 and 8.2.**
- **Publishing a built-in name.**
  - **Was:** "refuses a built-in name → `ManifestError`".
  - **Now:** `SpecError`, 422 `SPEC_INVALID`, through V-04.
  - **Why:** the name is part of `adapter.yaml`, and no manifest is involved.
- **Creating a draft with a built-in name** gives `AdapterExists`, 409 `ADAPTER_EXISTS`, as the
  endpoint table asks.
- **`publish(draft_dir, home, name, version, *, reserved)`** also refuses an `adapter.yaml`
  that names another (name, version).
- **`import_zip(data, drafts, max_mb=50)` returns the new `Draft`**, not a path.
  - It does not refuse a (name, version) that is already published; publishing does. So an
    exported adapter can be imported, edited and published as a new version.
  - A `DEFINITION_HASH` inside the zip is dropped.
  - Every check runs before anything is written (ST-08). The draft's name and version come
    from the zip's `adapter.yaml`.
- **`delete`** renames the version away (`.delete-*`) before removing it, so readers never see
  half a directory. It removes the name directory with its last version.
- **`export_zip`** writes the entries sorted, so an export is reproducible.

## B. Additions

### AB-04 `when` on a feature

- **Section 3.2, `FeatureDecl`.**
- **Now:** `when: {param: name, one_of: [...]}` or `{param: name, none_of: [...]}`. The feature
  is built only while the param's value is in, or not in, the list. V-04 checks:
  - that the param exists;
  - that a permuted feature has the same `when` as its source.
- **Why:** MPRA builds `mfe` only when `structure` is not `"none"`. Without `when`, AC-01 could
  not reach parity.

### AB-05 More helpers move into `featurekit`; shared table readers

- **Section 5.6.**
- **Was:** "`crossed`, `by_fraction`, `window_codes`, `trend_plant`, `hash64` (from
  `leader_hash`) move from `mpra.py` into `featurekit`".
- **Now:**
  - These moves also include `gc_fraction`, `fold_mfe` (MPRA's `mfe`) and `hash_bucket` (the
    rule of `group_of`).
  - `window_codes` gains `last=True` (for `first`).
  - `by_fraction` gains `standardise=True` (`continuous: {standardize: false}`).
  - `mpra` imports them; its names (`leader_hash`, `mfe`, ...) stay as aliases.
  - The wide and long readers, `file_positions`, `align` and `check_widths` are in
    `data.adapters.utils.tables`, shared by `mpra` and `SpecAdapter`.
- **Why:** the builtins `gc`, `fold_mfe` and `hash64` and the unit rules must give exactly
  MPRA's values (SR-06, DA-04). Sharing the code is how they do.
- **Tests:** DA-09 (the MPRA suite, unchanged), DA-01 to DA-04.

### AB-06 Data exceptions pickle with their fields

- **Section 6, "Exceptions in the child".**
- **Now:** every data exception defines `__reduce__`: `ManifestError`, `ReaderError`,
  `UnknownAdapter`, `ContractViolation` and the adapter errors (`SpecError`, `StarlarkError`,
  `AdapterExists`, ...).
- The worker also registers a `ForkingPickler` reducer for the core's `InvalidDataset`. The
  core is unchanged.
- **Why:** with the default pickling, an exception arrives with its message as its first
  argument, so `ReaderError.line` or `InvalidDataset.violations` came back garbled (SB-05).

### AB-08 Integers: signed or unsigned 64-bit

- **Section 4.1, `to_starlark` / `from_starlark`.**
- **Was:** "`int` (64-bit)".
- **Now:** −2⁶³ ≤ v < 2⁶⁴.
- **Why:** `hash64` returns an unsigned 64-bit value.

### AB-09 Levels: derived where the source fixes them, required for hooks

- **Sections 3.2 and 5.4.**
- **Now (V-04):**
  - A `position_index` feature is not crossed, and is `categorical` without `levels` (P is
    derived).
  - A `window` feature is crossed, and is `multi_categorical` without `levels` (4 × width is
    derived).
  - A Starlark `categorical` or `multi_categorical` feature needs `levels`.
  - `levels` always counts codes before crossing.
- **Also:** a permuted feature is crossed and encoded as its source. `subsample` must be the
  last drop rule.
- **Why:** levels that contradict the data would only fail later, as a contract error.

### AB-13 Drop rules: `reads` and order

- **Sections 4.2 and 5.2.**
- **`reads`** maps every independent replicate to its total reads. It is `None` for a replicate
  that does not list the unit, which is what `missing_replicate` detects. Before that rule has
  run, a hook can see such units.
- **The drop list** is rule by rule, in YAML order, and in unit id order within a rule.
  `mpra.units` lists its drops in unit order. The leaders and their reasons are the same, and so
  is the QC (DA-05, AC-01).
- **`min_reads`** counts a missing replicate as 0 reads.

### AB-14 Registry and version resolution

- **Sections 7.2 and 7.3.**
- **`base.get(name, version=None)`**, in this order:
  1. a draft served by `base.override(adapter)` (a context variable: validation runs a draft by
     its name);
  2. a built-in adapter, where another `version` gives `UnknownAdapter("name version", ...)`;
  3. a stored adapter, `version` or the latest. An `adapter.yaml` naming another (name,
     version) than its directory gives `DefinitionModified`.
- **New helpers in `base`:**
  - `builtins()` (the built-in names);
  - `repository()`;
  - `use_store(home, hooks)`;
  - `override(adapter)`;
  - `for_manifest(manifest)`.
- **The adapter home** is, in order: the service config `adapter_home`, the environment variable
  `ADAPTER_HOME`, or `adapter_store/` at the repository root.
- **Resolution happens once, in `manifest.load`.** The manifest records:
  - `adapter_version`, the version a build uses: the pinned one, or the latest at load time;
  - `adapter_pinned`, whether `[dataset] adapter_version` was written.

  Every later step (`assemble`, `conformance`, `pipeline`, `store`) calls
  `base.for_manifest(manifest)`. Publishing a newer version while a dataset is registered
  therefore never changes that dataset's adapter.
- **`[dataset] adapter_version`** must be `X.Y.Z` (`contracts.VERSION`, shared with
  `utils.spec`).

### AB-15 Provenance, fingerprint, cache key and run record

- **Section 7.3.**
- **Provenance.** `adapter_version` is already a provenance key for every adapter. A stored
  build adds `adapter_kind = "stored"` and `adapter_definition_hash`. `check_contract` requires
  these two keys exactly when `adapter_kind` is `"stored"`.
- **Fingerprint.**
  - `manifest.fingerprint(raw, digests, stored=None)` includes (name, version, definition_hash)
    for a stored adapter only.
  - Built-in fingerprints are unchanged, so existing caches and recorded fingerprints stay
    valid.
- **Cache key.** `store.key` appends `definition_hash` for a stored adapter.
- **Run record.** The run record's `adapter` gains `definition_hash` (`null` for a built-in).

### AB-17 Drafts on disk

- **Section 8.**
- **Layout.** A draft `<id>` (16 hex digits) is the directory `ADAPTER_HOME/.drafts/<id>/`, with:
  - its metadata in `.drafts/<id>.json`;
  - its last validation in `.drafts/<id>.validation.json`.

  Names starting with "." are never drafts or adapter versions. Every write is atomic, and
  replacing the fixture swaps the whole folder.
- **New draft.** A draft without `base` holds a minimal valid `adapter.yaml`
  (`build.drafts.TEMPLATE`: a position covariate, no catalog) and an empty `fixture/`. Its
  `problems` therefore name the missing `fixture/manifest.toml` until a fixture is uploaded
  (AP-01).
- **Two hashes.**
  - `DraftInfo.content_hash` is the hash of every file of the draft, fixture included
    (`definition.tree_hash`). A validation holds for exactly this content.
  - `definition_hash` (section 7.3) excludes the fixture.
- **Editable files.** `PUT` and `DELETE` accept `adapter.yaml` and `logic/<name>.star` only;
  only logic files can be deleted.

### AB-18 Validation

- **Sections 8.3 and 9.1.**
- **Stages.** Validation runs on a snapshot copy of the draft, and its `content_hash` is the
  snapshot's. A file written during validation therefore makes the result stale, never wrong.
  The stages, with the names that `stage.finished` and `ValidationReport.stages[].stage` carry:

  | Stage | Checks |
  | --- | --- |
  | `spec` | V-01 to V-05 |
  | `logic` | V-06, V-07 |
  | `build` | V-08 |
  | `conformance` | V-09 |

  After a failed stage, the later ones are `SKIPPED`. `conformance` is `FAILED` when any check
  fails.
- **One worker for all checks.**
  - **Was:** "Conformance CF-01…CF-07 on the fixture, each build in a worker".
  - **Now:** the whole validation runs in one worker, conformance included.
  - **Why:** the worker already isolates the draft's logic from the service. One process per
    build would multiply the start-up time (about 2 s each) by the dozen builds of CF-01 to
    CF-07.
- **`ValidationResult`** (`build.validate`) has the fields `content_hash`, `ok`, `errors`,
  `warnings`, `stages`, `conformance`, `dataset`, `qc`. The service maps it to
  `ValidationReport`.

### AB-19 Warning rules

- **Section 9.2.** The table's conditions, made exact:
  - **`FEATURE_EQUALS_BASELINE`:** the hypothesis' columns lie in the span of the baseline
    covariates' columns (a rank test on the fixture's design). It is skipped for designs above
    5 000 000 cells.
  - **`LARGE_DESIGN`:** estimated on the fixture, as units × positions × the components'
    columns × 8 bytes.
  - **`FIXTURE_TOO_SMALL`:** fewer than 2 independent replicates, or a declared drop reason the
    fixture never produces.
  - **`LOW_SUPPORT`:** a share outside [1 %, 99 %] of the kept units.
  - **`SINGLETON_GROUPS`:** more than half the groups hold one unit.
  - **`FEATURE_CONSTANT_WITHIN_UNITS`:** every unit's rows are identical across its positions.

### AB-20 Isolation

- **Section 6.**
- **Limits count from the task's start.** The child reports "ready" once its imports are done;
  CPU and resident memory count from that baseline.
  - **Why:** the imports alone take about 2 s of CPU and a large part of the small memory
    limits the tests use.
- **The watchdog runs on every platform.** It polls every 200 ms with `psutil`. POSIX also sets
  `RLIMIT_CPU` and `RLIMIT_AS` in the child, relative to its usage at that point, and maps
  `SIGXCPU` to `CPU`.
- **A result above `max_result_mb`** is `LimitExceeded(MEMORY)`.
- **Results and events.** The result goes through a file, written atomically; events go through
  a queue. The child's stderr goes to a file, whose last 4 KB become `WorkerFailed.stderr_tail`
  (the Problem lists its last 20 lines).
- **Tasks:** `build`, `validate`, `preview` and `hooks` (AB-10). Tests can also name a task as
  `"module:function"`.
- **Faster worker start.** `service.runner` imports the planner and `convert` only where a run
  needs them. A worker then starts in about 2 s instead of 6 s.
- **Errors.** `LimitExceeded(kind, limit, used)` is 422 `LIMIT_EXCEEDED`;
  `WorkerFailed(exit_code, stderr_tail)` is 500 `WORKER_FAILED`.

### AB-21 Service configuration

- **Section 6, `WorkerLimits`; section 7.1, `home`.**
- **`ServiceConfig` gains:**
  - `adapter_home` (default `None`: `ADAPTER_HOME`, else `adapter_store/`);
  - `worker_cpu_seconds` (600);
  - `worker_memory_mb` (4096);
  - `worker_wall_seconds` (900);
  - `worker_max_result_mb` (2048).

  Each limit must be > 0.
- **CLI flags:** `--adapter-home`, `--worker-cpu-seconds`, `--worker-memory-mb`,
  `--worker-wall-seconds`, `--worker-max-result-mb`.
- **Start-up.** The service creates the adapter home and its `.drafts/` when it starts.

### AB-22 DTOs

- **Section 8.1.**
- **`GET /adapters` and `GET /adapters/{name}`** both return `StoredAdapterInfo`, a superset of
  `AdapterInfo`. It keeps `params`, `catalog` and `settings`, and adds:
  - `kind`, `definition_hash`, `description`, `unit`, `positions`, `published_at`;
  - for a built-in adapter, `kind = "builtin"` and `null` for the other five.

  `published_at` is the time `DEFINITION_HASH` was written (ISO, UTC). `AdapterInfo` no longer
  appears in the schema.
- **`Dataset` gains `warnings: [Warning]`.** It holds `ADAPTER_VERSION_NOT_PINNED` for a stored
  adapter the manifest does not pin.
- **`DraftInfo.problems`** is one `SPEC_INVALID` Problem listing every layout and fast-check
  problem; it is empty when there are none.
- **`ValidationReport`:**
  - `stages[].stage` is one of the four stage names of AB-18;
  - `qc` is the fixture build's `QCInfo`, as for datasets;
  - `problems` holds one Problem per error that failed a stage; with the stages after it
    `SKIPPED`, that is the error of the first failed stage.
- **`PreviewRequest`:** `{feature, n_units}`, with `n_units` from 1 to 200 (default 20).
- **`Distribution`:** `{n_units, n_missing, levels_used, mean, sd}`:
  - `levels_used` is set for flag and categorical features;
  - `mean` and `sd` are set for continuous ones.
- **Builder DTOs:** `CreateDraft`, `FileInfo`, `ValidationSummary`, `FileContent`, `WriteFile`,
  `StageInfo`, `CheckInfo`, `FeatureSummary`, `CatalogEntry`, `DatasetSummary`, `JobRef`,
  `PreviewUnit`.

### AB-23 Endpoints, jobs and error codes

- **Sections 8.2, 8.3 and 9.3.**
- **Job events.** The only job route is `GET /jobs/{job_id}/events`, with the run stream's SSE
  rules (`Last-Event-ID`, `?after=`). It ends after the final `job.status`. The job events are
  the separate set `models.JOB_EVENTS` (`job.status`, `stage.finished`, `check.finished`,
  `job.error`); the run events in `EVENTS` are unchanged.
- **Job failures.** A validation whose worker fails still stores a failed report, then emits
  `job.error`, then `job.status` FAILED.
- **Codes not named in the table:**

  | Case | Response |
  | --- | --- |
  | `GET .../validation` before any validation | 409 `CONFLICT` |
  | A second validation, or a draft delete, while a job runs | 409 `CONFLICT` |
  | Export or delete of a built-in adapter | 409 `CONFLICT` |
  | Delete of a version a registered dataset uses | 409 `CONFLICT` |
  | Preview of an unknown feature | 422 `SPEC_INVALID` |
  | Unknown draft or draft file (`DraftNotFound`) | 404 `NOT_FOUND` |
  | `DefinitionModified` | 500 `DEFINITION_MODIFIED` |

  A run keeps its dataset registered, so "used by a registered dataset" covers active runs.
- **`StarlarkError(kind)`** is `STARLARK_<kind>`. Its Problem lists file, line, function and
  unit id where known.

### AB-25 Renaming a draft (added Nov 16, 2026)

- **Sections 7.5, 8.2.** The spec fixes a draft's name and version when it is created. A draft
  could therefore not be published once its (name, version) was published, short of deleting
  the published version.
- **Now:** `PATCH /adapter-drafts/{id}` with `RenameDraft {name, version}` returns the
  `DraftInfo`. `DraftRepository.rename` rewrites the top-level `name:` and `version:` of
  `adapter.yaml`, as a draft copied from a published adapter is rewritten, and updates the
  draft's record.
  - **Refused** as `create` refuses: a malformed name or version (422 `SPEC_INVALID`), a
    built-in name or a published (name, version) (409 `ADAPTER_EXISTS`); an unknown draft is
    404 `NOT_FOUND`.
  - **Validation.** The content changes, so the last validation no longer covers it.
  - **Discovery** is unaffected: the data-contract hash holds neither name nor version, so
    applied runs do not go STALE.
- **App:** frontend log E-8. **API:** API log AC-49.
- **Tests:** AP-11 (`test_stored_service.py`); the contract lists the route.

## C. Test suite

### AB-24 Notes on individual tests

- **SS-08.** The fixture manifest sets `n_groups = 4`. The test checks the manifest's value, then
  a value set over it, unit by unit against `mpra.group_of`.
- **SR-03.** `open`, `exec`, `eval`, `__import__`, `getattr` and `globals` fail as undefined
  names (AB-03). "No host attribute" is checked as `encode(u).__class__` failing at runtime.
- **SR-04.**
  - Starlark has no `set` global (it is a compile error), so a hook cannot return a set.
  - The set case is therefore checked where a set could enter: `to_starlark({1})` is `TYPE`.
  - A returned function is `TYPE`.
- **SR-05.** Runs through `assemble.build` on the fixture with `uaug` returning `1`.
- **SR-08.** The same batch of `hash64`, `rng_normal` and `orf_classes` calls, twice in-process
  and in two workers, gives identical results.
- **SB-01.**
  - `range` takes 32-bit arguments only (`range(10**12)` is a runtime error), so the hook loops
    over `range(2147483647)`.
  - "Within `cpu_seconds + 2` s" is checked on the CPU time the limit reports:
    2 < used < 4. Wall time includes the worker's start.
- **SB-02.** The hook builds strings of 1 000 characters, so memory, not CPU, runs out first
  under `cpu_seconds 2`, `memory_mb 256`.
- **SB-03, SB-04, SB-05** use the test-only tasks `sleep_task`, `exit_task` and
  `reader_error_task` in `test/service_helpers.py`.
- **SB-06** runs in a fresh Python process, because the test process itself has loaded
  Starlark. The process publishes the stored MPRA, registers its fixture through the API, and
  prints every loaded `starlark` module (none).
- **DA-01, DA-03.** The comparisons are of `SpecAdapter.read` and `count_tables` with
  `mpra.read` and `mpra.count_tables`, which use the same readers (AB-05).
- **DA-02.** The long reader is checked two ways:
  - the fixture rewritten as long files builds the same units and counts;
  - the reader's errors are checked directly.
- **DA-07.** Uses an added stratum `gc_class`. A crossed stratum is rejected at V-04.
- **DA-08.** The bad plant is checked when it is called, because plants run in the analysis,
  not in the build.
- **DA-10** parametrises over every definition under `test/stored/`. The existing conformance
  test, data spec DA-05, now parametrises over `base.builtins()`.
- **ST-05** checks the warning through `service.convert.dataset_warnings`. AP-08 checks it on
  the `Dataset` DTO.
- **AP-04 and AP-05** share one module fixture: the stored MPRA is built, validated and
  published through the API. AP-05 is the publish attempted between an edit and its undo.
- **AC-01** builds both adapters from manifests that name the mCherry files by absolute path.
  It needs `tmp/gse114002_mcherry` and ViennaRNA, and is marked `slow`.
- **AC-02** runs both datasets with `seed = 11` and the hypotheses UAUG, UORF, KOZAK and
  SHUFFLED, to bound the run time. It is marked `slow`.
- **Test home.** `test/conftest.py` points `ADAPTER_HOME` at a temporary folder for the whole
  session, so no test writes to `adapter_store/`.
- **Shared helper.** `problem(response, status, code)` moved into `test/service_helpers.py`. It
  checks the error envelope, and both service test files use it.
