# Analysis service API: spec change log

This log records every change made to *Analysis service API: specification for TDD*
(v0.1, Nov 13, 2026) while the service (`src/service/`) and its tests were built. It is kept by
hand, not in git. The spec's two requests to existing code are logged where that code lives:

- CR-3 (planner progress callback): `docs/SPEC_CHANGES.md`, SC-09;
- DC-10 (run record as a value) and the export helpers the service shares with the pipeline:
  `docs/DATA_SPEC_CHANGES.md`, DS-17.

Each entry gives:

- the spec section;
- the original text, quoted exactly ("Was"), where the spec had one;
- the replacement ("Now");
- why it changed;
- the code and tests it affects.

Entries are in five groups:

- **A. Corrections.** The spec was wrong, contradicted itself, or could not be tested as
  written.
- **B. Additions.** The spec was silent or ambiguous, and a rule is added.
- **C. Test suite.**
- **D. API 0.2.** The backend additions requested by *Frontend (TypeScript) specification for
  TDD* (Nov 13, 2026), section 10, and the contract-file rule of its section 11 (R-7). The
  service reports `api_version` 0.2.0.
- **E. Adapter builder.** What *Adapter builder backend: specification for TDD* (Nov 14, 2026)
  changes in this API; the details are in `docs/ADAPTER_BUILDER_SPEC_CHANGES.md`.

## Status (Nov 13, 2026)

- **Code.** `src/service/`, in layers (each module imports only from its own layer or below):

  | Layer | Modules |
  | --- | --- |
  | 0 | `models`, `config` (added), `errors` (added) |
  | 1 | `convert`, `registry` |
  | 2 | `runner`, `jobs` |
  | 3 | `app` |
  | 4 | `openapi`, `__main__` |

- **Contract.** `frontend/openapi.json` is generated (`python -m service.openapi -o
  frontend/openapi.json`). It is not committed: commits are the owner's.
- **Tests.** Every test of the spec is implemented, plus the additions in AC-30:
  - `test/test_service_api.py`: SV, DS, PV;
  - `test/test_service_runs.py`: RN;
  - `test/test_service_contract.py`: CT-01, CT-02;
  - `test/test_data_boundary.py`: CT-03 and the service's layering;
  - `test/test_planner.py`: PL-06, PL-07 (slow, SC-09);
  - `test/test_data_specs_export.py`: EX-08.
- **Slow.** RN-08, PL-06 and PL-07 are marked slow and were run once by hand; they pass.
- **End to end.** `python -m service` was started with the default process executor and
  driven over real HTTP: register, upload, run, the live event stream, verdicts, CORS
  preflight, and a 404 Problem.
- **Dependencies.** `requirements.txt` adds fastapi, pydantic, uvicorn, python-multipart and
  httpx. python-multipart (needed for uploads) was installed for this work.

---

## A. Corrections

### AC-01 DS-04: Windows absolute filenames never reach the service

- **Section:** 10, DS-04.
- **Was:** "Upload rejects, with 422 `UPLOAD_INVALID` and nothing written: … an absolute
  filename".
- **Problem:** python-multipart reduces a filename that starts with a drive and a backslash
  (`C:\x.tsv`) or with `\\` (`\\host\x.tsv`) to its last segment, an old workaround for
  browsers that sent full paths. The service receives `x.tsv`, a valid relative name. Such an
  upload cannot be rejected, and accepting it writes nothing outside the upload folder.
- **Now:**
  - Over HTTP, DS-04 sends the absolute forms that do arrive: `/abs.tsv`, `C:/abs.tsv`,
    `D:rel.tsv`.
  - `app.upload_paths` is also tested directly with `C:\abs.tsv` and `\\host\share.tsv`, which
    it refuses.
- **Tests:** `test_ds04_upload_rejects_bad_names`,
  `test_ds04_upload_paths_reject_windows_absolute_names`.

### AC-02 RN-08: the order of the two cancellations

- **Section:** 10, RN-08.
- **Was:** "Cancel a RUNNING run whose job sleeps → 200 CANCELLED … Cancel a QUEUED run behind
  it → CANCELLED, and it never starts."
- **Problem:** With two runs and one slot, cancelling the RUNNING run first frees the slot,
  and the QUEUED run starts at once. It can then no longer be cancelled while queued, nor be
  shown never to start.
- **Now:** The QUEUED run is cancelled first, then the RUNNING one. Every check of the spec
  is kept. "Never starts" is checked as `started_at` null and an event stream whose statuses
  are exactly QUEUED, CANCELLED.
- **Tests:** `test_rn08_cancel_with_the_process_executor`.

### AC-03 RN-08: "the child process no longer exists"

- **Section:** 10, RN-08.
- **Now:** The test checks that the job's `multiprocessing.Process` is no longer alive and has
  an exit code. psutil is listed in `requirements.txt` but is not installed, and Windows has
  no signal-0 probe (`os.kill(pid, 0)` terminates the process there).
- **Tests:** `test_rn08_cancel_with_the_process_executor`.

### AC-04 RN-06: a non-finite beta

- **Section:** 10, RN-06.
- **Was:** "A beta of inf is returned as "Infinity"."
- **Problem:** TinyRibo's dispersion beta is finite, so the shared TinyRibo run cannot show it.
- **Now:** RN-06 checks TinyRibo's verdicts against the pipeline's `verdicts.tsv`, and a
  second test converts a T10 outcome with g\_rw = −inf, ci\_rw = (nan, 0.5) and beta = inf.
  Their evidence is returned as "-Infinity", ["NaN", 0.5] and "Infinity".
- **Tests:** `test_rn06_verdicts`, `test_rn06_non_finite_evidence`.

### AC-05 One catalog rule for every adapter

- **Section:** 7.2, `adapter_info`.
- **Was:** "Catalog: for `ribo`, every entry of `ribo.CATALOG`; for other adapters,
  `adapter.catalog(params, everything)`".
- **Now:** Every adapter, ribo included, is asked through the protocol:
  `adapter.catalog(param_defaults, everything)`, where `everything` is a container holding
  every name. A ribo special case would make the service know an assay. For ribo the result
  is every entry of `ribo.CATALOG`, in order (SV-02 checks the names). This needed
  `ribo.catalog` to accept any container (DS-17).
- **Affects:** `convert.adapter_info`, `convert._Everything`.

### AC-06 Where the tables and the event log are built

- **Section:** 2 (architecture table), 7.3, 7.4.
- **Was:** "`service.runner` … Uses: core.planner, data.export, data.qc"; "tables are built
  from them in the service process with `data.export.tables` and `data.qc.tables`";
  "`service.jobs`: FIFO queue, executors (inline, process), event log, cancellation".
- **Now:**
  - The runner uses only `core.planner` and `data.specs.spec_id`. The service process builds
    the tables in `jobs` with `data.export.run_tables`, which calls `export.tables` and
    `qc.tables` and which `pipeline.run` also uses (DS-17). One implementation means the API
    tables and the pipeline's TSV files cannot drift.
  - `EventLog` is in `registry`, because a run's registry entry holds it (7.1: "entry =
    {dto, specs, event log, …}"). `jobs` appends to it.
- **Affects:** `runner`, `jobs.JobManager._done`, `registry.EventLog`.

---

## B. Additions

### AC-10 Configuration and errors are modules

- **Section:** 2, 8.
- **Now:**
  - `service.config.ServiceConfig`: a frozen dataclass with the settings of section 8.
    `max_upload_mb` is a float. A wrong executor, `max_concurrent_runs < 1` or
    `max_upload_mb <= 0` raises ValueError.
  - `service.errors`: `ApiError` and one subclass per service error. Each class carries its
    status, code and title: `RequestInvalid`, `UploadInvalid`, `UploadTooLarge`, `NotFound`,
    `RunNotFinished`, `Conflict`, `LocalPathsDisabled`. `convert.problem` turns them, and the
    data and core exceptions, into Problems.
  - `create_app(config=None, *, job_target=None)`. `job_target` replaces `runner.run_specs`
    as the job. It is a test seam (RN-04, RN-08, RN-11), not a user setting.
  - `app.state` holds `config`, `registry`, `jobs` and `workspace`, for tests.

### AC-11 The workspace

- **Section:** 8, `workspace`.
- **Now:**
  - Without a configured folder, a temporary folder `analysis-service-*` is made on first use
    and removed at shutdown (the app's lifespan).
  - A configured folder (`ServiceConfig.workspace`, used by the tests) belongs to the caller
    and is not removed.
  - Uploads go to `<workspace>/uploads/<dataset id>/`, which is removed when the dataset is
    deleted or its registration fails.
  - At shutdown, the queue is emptied and running child processes are terminated.

### AC-12 Problems

- **Section:** 4.
- **Now:**
  - `code` is an enum of the 14 codes of section 4.
  - `detail` is always present; `problems` defaults to [].
  - Titles: Invalid manifest, Unreadable input file, Input contract violated, Unknown
    adapter, Invalid dataset, Invalid analysis spec, Invalid request, Invalid upload, Upload
    too large, Not found, Run not finished, Conflict, Local paths disabled, Internal error.
  - `problems` per exception: ManifestError and ContractViolation `.problems`; InvalidDataset
    `.violations`; every other mapped error `[str(exc)]`, which for ReaderError names the
    file and the line.
  - REQUEST\_INVALID lists one line per field error, `"<location>: <message>"`. The location
    is the dotted field path without the leading `body`, so `{"n_permutations": 9}` gives
    "n\_permutations: Extra inputs are not permitted". Query and header errors keep their
    prefix ("query.limit: …").
  - Errors the framework raises itself: an unknown route is 404 NOT\_FOUND. Any other HTTP
    error (for example 405 Method Not Allowed) keeps its status, with code REQUEST\_INVALID
    and its headers (such as Allow).
  - The body's media type is `application/json`, which every generated client parses.
    `application/problem+json` would be the RFC's type, but generated clients do not
    reliably parse it.
  - 500 INTERNAL has detail "<exception type>: <message>". Every route documents 500.

### AC-13 Models

- **Section:** 5.
- **Now:**
  - Named nested models: `AdapterRef` (Dataset.adapter), `CurrentTask` (Progress.current),
    `DesignSpace` and `Prices` (AnalysisSettings).
  - `Real` is a finite number or one of "Infinity", "-Infinity", "NaN". A non-finite float
    given as a number is refused, so a missed `convert.real` fails loudly instead of being
    sent as `null`.
  - `Json` fields (`default`, `manifest_analysis`, `settings`, `spec`, the record) are
    unconstrained in the schema.
  - **AnalysisSettings: omitted versus null.** An omitted field is "not set" and keeps the
    manifest's or the default value (`model_dump(exclude_unset=True)`). The schema shows no
    default. `null` is valid only where the type allows it (`strata`, `n_folds`); `null`
    elsewhere is 422 REQUEST\_INVALID, not a crash in the core.
  - `RegisterDataset.manifest_path` must be absolute (422 REQUEST\_INVALID). The path is
    recorded as given.
  - `SettingInfo.type` is derived from the `AnalysisSettings` annotations; its `default` is
    the merged core and adapter default, as JSON (`data.export.jsonable`). A test pins
    `AnalysisSettings`' fields to the settable `AnalysisSpec` fields, in order.
  - `ParamInfo.type` is from the default's Python type (bool, int, float, str; list or tuple →
    "list"). An adapter parameter of another type raises TypeError: the enum has no other
    value.

### AC-14 Datasets

- **Section:** 6, `POST /datasets`, `POST /datasets/upload`.
- **Now:**
  - The build uses `data.store.cached_build(manifest, None)`: no cache folder (no
    persistence), so every registration builds. The run record's `build_hit` is that value
    (false), as `pipeline.run` records it.
  - Ids are unique among all ids the registry has issued, including ids reserved for uploads
    that then failed.
  - **Upload names.** "\\" is read as "/". A name is refused (422 UPLOAD\_INVALID, every
    problem listed) if it is empty, starts with "/", holds ":" (a drive or a Windows stream
    name), or has an empty, "." or ".." segment. Names that differ only in case are
    duplicates, because they collide on Windows and macOS.
  - **Upload size.** The total is checked after the request body is received: FastAPI parses
    a multipart body before the endpoint runs. Too large → 413, nothing written.
  - Order of checks: names (422), then size (413), then files are written and the dataset
    built. A build error (for example MANIFEST\_INVALID) removes the folder.
  - Relative folders in names are kept (`counts/r1.tsv`).

### AC-15 Specs are checked by the planner before a run is queued

- **Section:** 6, `POST /datasets/{id}/preview`, `POST /runs` ("specs built and validated
  before the response").
- **Now:** After `data.specs.build`, each spec goes through `planner.check_preconditions` on
  the dataset. A spec the planner would refuse (for example a baseline covariate the dataset
  lacks) is 422 INVALID\_SPEC at preview and at run creation, not a FAILED run later.
- **Effective settings** are the manifest's `[analysis]` table updated by the request's set
  fields (AC-13). `Run.settings` is that mapping as JSON. It holds the manifest's and the
  request's keys, not the defaults; the full values of each spec are in the spec preview and
  the run record.

### AC-16 Runs and jobs

- **Section:** 5.4, 7.4.
- **Now:**
  - The first event is `run.status` QUEUED, sent when the run is queued.
    `POST /runs` returns the run as QUEUED, even if a free slot starts it before the response
    is sent.
  - `Progress.current` is the last finished node; it is null once the run has ended.
  - **Inline executor.** Cancelling a RUNNING run is 409 CONFLICT ("this executor cannot
    cancel a running job"). Cancelling a QUEUED run works.
  - **Process executor.** The child is started with the spawn method; its events and result
    come back over a multiprocessing queue, read by one thread per job. Cancel terminates the
    child and waits for it before responding.
  - If the child exits without a result, the run is FAILED with INTERNAL "RuntimeError: the
    worker process exited with code N".
  - If a job cannot be started at all (for example the child cannot be spawned), the run is
    FAILED with that error, after a `run.error` event.
  - An error while building the tables or the record after a successful job also fails the
    run.
  - After a cancel, late events and the result of the job are dropped. No results are kept.
  - `GET /runs?dataset=` with an unknown dataset id returns [].

### AC-17 Results

- **Section:** 5.5, 6.
- **Now:**
  - `GET /runs/{id}/verdicts` lists the RAN T10 outcomes, the same rows as the `verdicts`
    table. T10 always runs, so it is missing only if T10 itself failed; that outcome is in
    the `tasks` table.
  - A run that ended FAILED or CANCELLED also answers 409 RUN\_NOT\_FINISHED for results.
  - Table checks in order: run exists (404); table name exists (404, even while the run is
    not finished); run SUCCEEDED (409); then `offset >= 0` and `1 <= limit <= 5000` (422).
  - The TSV download is `text/tab-separated-values; charset=utf-8`, with
    `Content-Disposition: attachment; filename="<name>.tsv"`.
  - `GET /runs/{id}/record` returns `data.export.run_record(...)`, so it equals the
    pipeline's `run.json` for the same manifest and settings.

### AC-18 The event stream

- **Section:** 5.4, 6.
- **Now:**
  - Each event is `id: N`, `event: <name>` and `data: <JSON>` lines, then a blank line.
  - While nothing happens, a comment line (`: keepalive`) is sent every 15 s.
  - The stream ends once the terminal `run.status` has been sent, so connecting to a
    finished run returns its whole history and closes.
  - A `Last-Event-ID` that is not an integer is 422 REQUEST\_INVALID.
  - Responses have `Cache-Control: no-cache` and `X-Accel-Buffering: no`.

### AC-19 The contract file

- **Section:** 9.
- **Now:**
  - Operation ids are the endpoint function names (`list_adapters`, `create_run`, …), so the
    generated client's method names are readable and stable.
  - The four event models are added to `components.schemas` in serialization mode (fields
    with defaults are required, as sent). A name clash with an API schema raises.
  - `python -m service.openapi` writes UTF-8 bytes with "\\n" line ends on every platform.
    `--output PATH` (`-o`) writes the file directly. Use it in Windows PowerShell 5, whose `>`
    re-encodes output as UTF-16.

### AC-20 Command line

- **Section:** 8.
- **Now:** `--cors-origin` is repeatable (`--cors-origin A --cors-origin B`). Without it, the
  default origin applies. The other options are as specified.

---

## C. Test suite

### AC-30 Added tests

- **API:**
  - `test_analysis_settings_are_the_settable_spec_fields` (AC-13);
  - `test_register_needs_an_absolute_path`;
  - `test_ds03_upload_keeps_relative_folders`;
  - `test_ds04_upload_rejects_duplicates`;
  - `test_ds04_failed_build_leaves_nothing`;
  - `test_pv_settings_override_the_manifest`;
  - `test_temporary_workspace_is_removed_at_shutdown`;
  - `test_config_is_validated`;
  - `test_cli_options`.
- **Runs:**
  - `test_create_run_errors`;
  - `test_a_job_that_cannot_start_fails_its_run`;
  - RN-01 also checks the progress at the end and `GET /runs/{id}/tables`;
  - RN-03 also checks limits 5001 and offset −1;
  - RN-05 also checks the record against the pipeline's `run.json`;
  - RN-07 also checks that results are 409 and that cancel is 409.
- **Layering** (`test_data_boundary.py`):
  - CT-03 also covers starlette, uvicorn, multipart and httpx;
  - service modules import only from their own layer or below;
  - service modules import, and read as attributes, only public names of the core and the
    data module.

### AC-31 How the tests run

- RN-01, RN-02, RN-03, RN-05 and RN-06 share one module-scoped TinyRibo run through the API,
  and one through `pipeline.run`.
- RN-04 and RN-11 use a job that waits on a `threading.Event` (inline executor).
- RN-08 uses `service_helpers.sleeping`, a job the spawned child can import. RN-08 is marked
  slow as specified (it takes about 1 s). RN-09 (about 8 s) is not.
- CT-01 reads `frontend/openapi.json` in text mode, so a CRLF checkout (git autocrlf) still
  compares equal.
- CT-02 checks each endpoint's success status and response model, the request bodies, the
  multipart upload, and that every 4xx/5xx response is a Problem.

### AC-32 SV-02 checks every adapter against its own declaration

- **Section:** 9, SV-02.
- **Was:** "GET /adapters: exactly one entry, ribo 1.0.0; params start min\_leader = 20,
  pos\_max = 300; 9 catalog entries; settings n\_folds 5, min\_total 10, prior\_sd 1.0, alpha
  0.05" (paraphrased: the test unpacked a one-element list and pinned ribo's values).
- **Now:** "GET /adapters lists every registered adapter, sorted by name. For each entry: the
  version and the param names (in order) are the adapter's; the setting types of n\_folds,
  strata, hypotheses and prices are `int|null`, `str|null`, `list` and `object`;
  GET /adapters/{name} returns the same entry."
- **Why:** The service's job is to list the adapters and pass their declarations through
  unchanged. Their values belong to the adapters and are tested with them
  (`test_data_adapters.py`, `test_data_mpra.py`). Pinning ribo's values here broke the test as
  soon as a second adapter (`mpra_polysome`, DS-18) was registered, although the service was
  correct.
- **Affects:** `test_service_api.py::test_sv02_adapters`.

---

## D. API 0.2

The frontend spec (section 10, "Backend additions this spec needs") asks for three additions.
None of them changes an existing response field or status; a 0.1 client keeps working.

### AC-40 `?after=` on the event stream

- **Section:** 5.4, 6 (`GET /runs/{id}/events`).
- **Was:** "Send `Last-Event-ID` to resume."
- **Now:**
  - The endpoint also takes the query parameter `after` (integer >= 0): events with an id
    greater than `after` are sent.
  - If both `after` and `Last-Event-ID` are given, the larger counts. A browser `EventSource`
    opened with `?after=N` keeps that URL when it reconnects, and adds the header with the
    last id it received, which is the more recent.
  - `after` < 0 or not an integer is 422 REQUEST\_INVALID.
- **Why:** a new browser `EventSource` cannot set headers, so a page that reloads mid-run
  could not resume.
- **Code:** `app.run_events`; `DESCRIPTION` of the OpenAPI schema.
- **Tests:** `test_rn02_resume_with_after`.

### AC-41 Label, modifier and skip-reason codes are enums

- **Section:** 5.5 (`Verdict`).
- **Was:** `label` an inline enum; `reason: str | None`; `modifiers: list[str]`.
- **Now:**
  - Three named schemas, so the generated TypeScript client has one type each:
    - `VerdictLabel`: RECOVERABLE, UNDERPOWERED, ABSENT\_AT\_ADEQUATE\_POWER,
      NON\_IDENTIFIABLE, NOT\_EVALUATED;
    - `Modifier`: TRANSFER\_INCONSISTENT, TRANSFER\_IMPRECISE, MULTINOMIAL\_COMPATIBLE,
      RESOLUTION\_LIMITED, WEAKLY\_IDENTIFIED, POWER\_FROM\_FORECAST, POWER\_UNKNOWN;
    - `SkipReason`: NO\_CROSS\_PAIR, NO\_HELD\_OUT\_GROUP, NO\_DISPERSION, NOT\_APPLICABLE,
      NO\_PLANT, NO\_MECHANISTIC\_MODEL, UPSTREAM\_FAILED, RECOVERABLE.
  - `Verdict.label: VerdictLabel`, `Verdict.reason: SkipReason | null` (set only for
    NOT\_EVALUATED), `Verdict.modifiers: Modifier[]`.
  - `EventTaskFinished.reason` stays a string: for a FAILED task it is the error message
    ("Type: message"), not a code. For a SKIPPED task it is a `SkipReason`; the schema's
    description says so.
  - The core has no constants for these codes; it writes them as string literals. The service
    declares the enums (`models.VerdictLabel`, `Modifier`, `SkipReason`, PEP 695 aliases, which
    pydantic emits as named schemas). A test reads the core's source and fails when a code is
    added or removed there.
- **Why:** frontend test VD-03 checks that every code has a plain-language text, reading the
  codes from the OpenAPI enums.
- **Code:** `models`.
- **Tests:** `test_code_enums_are_the_cores`, `test_code_enums_are_named_schemas`;
  `test_rn06_non_finite_evidence` now uses real modifier codes (it used "A" and "B").

### AC-42 `n_runs` and `latest_run` on Dataset

- **Section:** 5.2 (`Dataset`).
- **Was:** no run information on a dataset.
- **Now:**
  - `Dataset.n_runs: int`: the number of the dataset's runs.
  - `Dataset.latest_run: RunRef | null`: `{id, status}` of the most recently created of
    them; null when there is none.
  - Both are computed when the response is made (`Registry._dataset_view`), so they are
    current in `GET /datasets` and `GET /datasets/{id}`. A new dataset has 0 and null.
- **Why:** the frontend's dataset list shows each dataset's run count and latest status
  without one request per row. The spec offered `latest_run` "or a `?dataset=` count";
  `latest_run` is chosen, and `n_runs` is added because the list shows the count too.
- **Code:** `models.RunRef`, `models.Dataset`, `convert.dataset`, `registry`.
- **Tests:** `test_ds01_register_tiny_ribo`, `test_dataset_counts_its_runs`.

### AC-43 Version

- `service.__version__` (and so `Health.api_version` and the OpenAPI `info.version`) is
  0.2.0.
- `frontend/openapi.json` is regenerated.

### AC-44 The contract-file command (frontend spec R-7)

- **Section:** 9 of this spec; frontend spec 11.2, R-7.
- **Was (frontend spec R-7):** "`python -m service.openapi` prints the schema to stdout;
  `--out PATH` writes it. Output: `json.dumps(schema, indent=2, sort_keys=True,
  ensure_ascii=False)` plus one trailing newline, so two runs on the same code give identical
  bytes. No Python module contains the string `frontend`; the path is given only by the
  Makefile and CI."
- **Now:**
  - `--out PATH` writes the file. `--output` and `-o` (AC-19) remain as aliases.
  - The dump uses `ensure_ascii=False`, as R-7 asks; it was ASCII-escaped before. Today's schema
    is pure ASCII, so `frontend/openapi.json` is byte-for-byte unchanged.
  - The docstrings of `service.openapi` and `service.models` no longer name the frontend.
- **Why:** the frontend spec's repository rules; RI-06 and RI-07 check them.
- **Code:** `src/service/openapi.py`, `src/service/models.py` (comments only).
- **Tests:** `test/test_repo_layout.py` RI-06, RI-07; `test/test_service_contract.py` (the
  committed file still equals `schema_text()`).

## E. Adapter builder

### AC-45 The adapter builder API

*Adapter builder backend: specification for TDD* (Nov 14, 2026) adds the builder routes and
worker isolation to the service. Its change log is `docs/ADAPTER_BUILDER_SPEC_CHANGES.md`. What
it changes in this spec's API:

- **`GET /adapters` and `GET /adapters/{name}`** return `StoredAdapterInfo`, a superset of
  `AdapterInfo` (AB-22).
- **`Dataset`** gains `warnings` (AB-22).
- **Run record.** Its `adapter` gains `definition_hash` (AB-15).
- **New routes:**
  - `/adapter-drafts...`;
  - `GET /jobs/{job_id}/events`;
  - `GET /adapters/{name}/versions`;
  - `GET /adapters/{name}/{version}/export`;
  - `POST /adapters/import`;
  - `DELETE /adapters/{name}/{version}`.

  Their events are `models.JOB_EVENTS` (AB-23).
- **New error codes:** `SPEC_INVALID`, `STARLARK_SYNTAX`, `STARLARK_LOAD_FORBIDDEN`,
  `STARLARK_RUNTIME`, `STARLARK_TYPE`, `STARLARK_CONTRACT`, `LIMIT_EXCEEDED`, `WORKER_FAILED`,
  `ADAPTER_EXISTS`, `DRAFT_NOT_VALIDATED`, `DEFINITION_MODIFIED` (AB-20, AB-23).
- **`ServiceConfig` and CLI.** New: `adapter_home` and the `worker_*` limits (AB-21).
- **Unchanged:** `api_version` stays 0.2.0, since every existing response keeps its fields.
- **Tests.** `test_service_contract.py` lists the new routes, request bodies, multipart uploads
  and job events. `frontend/openapi.json` is regenerated.

### AC-46 What the builder's web app needs (its BA-1 to BA-3)

*Adapter builder frontend: specification for TDD* (Nov 14, 2026), section 10, asks for three
small backend additions. Its change log is `docs/FRONTEND_SPEC_CHANGES.md`, group E.

- **BA-1 `DraftInfo.active_job: JobRef | null`.** The validation job of the draft that is
  still running, else `null`. It comes from the registry's `active_job` (the same lookup that
  makes a second validation a 409 `CONFLICT`), through `convert.draft_info(draft, active_job)`.
  Every route that returns a `DraftInfo` fills it. A page reloaded during a validation, or a
  409, finds the running job this way.
- **BA-2 `Problem.location: SourceLocation | null`.** `SourceLocation` is `{path, line,
  column}`; `path` is relative to the draft (`logic/features.star`), `line` and `column` are
  1-based or `null`.
  - **Always present.** Every Problem, of every route and of `job.error`, carries the field;
    it is `null` where nothing is known. The error envelope's field set (checked by
    `test/service_helpers.py`) gains `location`.
  - **Filled only for Starlark errors** that name their file (`StarlarkError` with a file:
    syntax, runtime, type and contract errors). The file name is joined to `logic/`.
  - **Not for fast checks.** The spec asked for locations of fast-check problems too; the
    definition checks report a message per rule, without a line, so their `location` is
    `null`.
- **BA-3 nested file paths.** `files/{path:path}` accepts a percent-encoded `/`
  (`logic%2Ffeatures.star`): checked on the real uvicorn server and in AP-10. No code change.
- **Unchanged:** `api_version` stays 0.2.0: the fields are additions.
- **Code:** `src/service/models.py` (`SourceLocation`, the two fields), `convert.py`
  (`problem`, `draft_info`), `app.py` (the builder router's `draft_info` helper).
- **Tests.** `test_ap10_active_job_locations_nested_paths` in `test/test_stored_service.py`
  checks:
  - the `%2F` round trip;
  - `active_job` while a job runs and after it;
  - the location `convert.problem` gives a Starlark error.

  `frontend/openapi.json` and `frontend/src/api/generated` are regenerated.

### AC-47 Feature discovery

*Feature discovery interface: specification for TDD* (Nov 15, 2026), section 9, adds eight
routes and the job kind `discover`. Its change log is `docs/DISCOVERY_SPEC_CHANGES.md`
(DI-12 to DI-14). What it changes in this spec's API:

- **New routes:** `GET /discovery/modules`; `PUT` and `DELETE
  /adapter-drafts/{id}/discovery-data`; `POST /adapter-drafts/{id}/discover`; `GET` and
  `DELETE /adapter-drafts/{id}/discovery`; `GET /adapter-drafts/{id}/discovery/runs/{run_id}`;
  `POST /adapter-drafts/{id}/discovery/runs/{run_id}/apply`.
- **New error codes:** those of 9.3, plus `JOB_ACTIVE`, `YAML_NOT_EDITABLE` and
  `DISCOVERY_BUDGET_EXCEEDED`.
- **New warnings:** `LEARNED_FEATURE_SPARSE`, `FIXTURE_ALL_DROPPED`.
- **Changed DTOs** (all additions):
  - `JobRef.kind`, `"validate"` or `"discover"` (DI-14, beyond the spec);
  - `DraftInfo.discovery_data` and `DraftInfo.discovery` (BA-5);
  - `FeatureSummary.dropped` and `DatasetSummary.discovery_overlap` (BA-4);
  - `EventStageFinished.stage` is any string, with optional `run_id`, `fraction`, `n_units`,
    `n_candidates` and `n_strong`.
- **File routes** document their 409 (`FILE_OWNED_BY_DISCOVERY`).
- **`ServiceConfig` and CLI:** `discovery_max_mb` (`--discovery-max-mb`) and
  `discovery_test_modules` (`--discovery-test-modules`).
- **Unchanged:** `api_version` stays 0.2.0: every change is an addition.
- **Tests.** `test/test_discovery_api.py` (API-01 to API-12); `test_service_contract.py` lists
  the routes, bodies and the multipart PUT; the AP-10 `active_job` assertion gains `kind`.
  `frontend/openapi.json` and `frontend/src/api/generated` are regenerated.

### AC-48 The first discovery modules

*Discovery modules v1: test specification* (Nov 16, 2026); its change log is
`docs/DISCOVERY_MODULES_SPEC_CHANGES.md`. What it changes in this spec's API (all additions):

- **`DiscoveryModuleInfo.score_description`** (string, 1 .. 120 characters; DM-08).
- **`SchemeRequest.redundancy_rho`** (number, default 0.9, 0.5 .. 1.0; 1.0 turns EC-08 off;
  DM-07). It is part of a run's scheme, so run ids change.
- **`CandidateRow.drop_reason`** gains `REDUNDANT`. The kept candidate a row is redundant with
  (`of`) is recorded in the run's `candidates.json`, not in the API.
- **Modules.** With `--discovery-test-modules`, `GET /discovery/modules` also lists
  `kmer_assoc` and `gapped_pair` (pending their gate, DM-14).
- **Unchanged:** `api_version` stays 0.2.0.
- **Tests.** API-01 lists five modules with the test modules on and checks
  `score_description`. `frontend/openapi.json` and `frontend/src/api/generated` are
  regenerated.

### AC-49 Renaming a draft

- **New route:** `PATCH /adapter-drafts/{draft_id}`, body `RenameDraft {name, version}`,
  response `DraftInfo`; errors 404, 409 `ADAPTER_EXISTS`, 422 `SPEC_INVALID`. The server
  rewrites `name:` and `version:` in the draft's `adapter.yaml` (builder log AB-25).
- **Unchanged:** `api_version` stays 0.2.0 (an addition).
- **Tests.** AP-11; `test_service_contract.py` lists the route and its body.
  `frontend/openapi.json` and `frontend/src/api/generated` are regenerated.

---

## F. Persistent storage (API 0.3)

*Persistent data storage and snapshots* replaces registration by server path and the upload
workspace with stored snapshots, and adds sources that pull data from HTTP APIs. Operators'
documentation: docs/STORAGE.md. This section supersedes AC-11 (the workspace) and the local
paths of AC-10.

### AC-50 Snapshots

- **New routes** (`Snapshot`, `SnapshotFile`; ids `snap_` + 16 hex):
  - `POST /snapshots`, optional body `CreateSnapshot {label}`: 201, a `PENDING` upload that
    expires after `staging_ttl_hours`.
  - `GET /snapshots?status=&origin=&source_id=`: newest first. `GET /snapshots/{id}`.
  - `PUT /snapshots/{id}/files/{relpath}`: the request body is the file
    (`application/octet-stream`, streamed; a `Content-Length` over `max_file_mb` is 413 before
    anything is read). 200 `SnapshotFile`; 409 once the snapshot is not `PENDING`; 422
    `UPLOAD_INVALID` for a relpath the storage rules refuse.
  - `DELETE /snapshots/{id}/files/{relpath}`: 204, while `PENDING`.
  - `POST /snapshots/{id}/commit`: 200 `COMMITTED`, or 422 `MANIFEST_INVALID` (the snapshot
    returns to `PENDING` with the problem in `error`). The manifest is loaded on the staged
    files; a declared path outside the snapshot is refused. Uploads report files the manifest
    does not name as the warning `UNDECLARED_FILES`.
  - `GET /snapshots/{id}/files` and `GET /snapshots/{id}/files/{relpath}` (the bytes, with an
    `ETag` of the digest; 409 `SNAPSHOT_NOT_COMMITTED` before the commit).
  - `DELETE /snapshots/{id}`: 204; 409 `SNAPSHOT_IN_USE` while a dataset, a registration in
    progress or an active pull uses it.
- **Errors never name server paths:** a staging or work folder reads `snapshot:<id>`, the data
  root `DATA_ROOT`.
- **Tests:** `test_service_snapshots.py` (S5 to S7, S10, S11, D1 to D6).

### AC-51 Datasets are built from committed snapshots

- **Section:** 5.2, 6 (`POST /datasets`, `Dataset`).
- **Was:** `RegisterDataset {manifest_path}`, any absolute server path, refused with 403
  `LOCAL_PATHS_DISABLED` under `--no-local-paths`; `Dataset.source` (`PATH | UPLOAD`) and
  `Dataset.manifest_path`.
- **Now:**
  - `RegisterDataset {snapshot_id, label?}`: 201 `Dataset`; 404 for an unknown snapshot, 409
    `SNAPSHOT_NOT_COMMITTED`. The snapshot's declared files are copied into a work folder
    (re-hashed, unless `--no-verify-blobs`) and built through a per-snapshot cache, so
    registering a snapshot again after a restart is normally a cache read.
  - `Dataset` drops `source` and `manifest_path` and gains `snapshot: SnapshotRef {id, origin,
    label}` and `label`.
  - `POST /datasets/upload` keeps its multipart form: it creates a snapshot, stages every
    part, commits and registers it. A failed call deletes the snapshot it created. The form
    must hold `manifest.toml` at its root.
  - `DELETE /datasets/{id}` removes the registration and its runs only; the snapshot stays.
  - The run record gains `snapshot {id, origin}`.
  - `LOCAL_PATHS_DISABLED` is removed from `ErrorCode`.
- **Why:** a path in a request let a client read any file the process can read, and the
  response leaked server paths.
- **Tests:** `test_service_api.py` (`test_register_needs_a_committed_snapshot`, the ported
  DS tests), `test_service_runs.py`, `test_stored_service.py`.

### AC-52 Sources and pulls

- **New routes** (`Source`, `Pull`; ids `src_` and `pull_` + 16 hex):
  - `POST /sources` (`CreateSource {name, connector, config, secret?, manifest_template?}`),
    `GET /sources`, `GET /sources/{id}`, `PATCH /sources/{id}` (`PatchSource`, every field
    optional; `"secret": null` removes the secret), `DELETE /sources/{id}`. The secret is
    write-only (responses carry `has_secret`) and encrypted with `SECRETS_KEY`; without the key
    a request that sets a secret is 503 `SECRETS_UNAVAILABLE`. 409 `PULL_ACTIVE` while a pull
    of the source runs.
  - `POST /sources/{id}/pulls`, optional body `StartPull {new_lineage}`: 202 `Pull`; 409
    `PULL_ACTIVE` or `LINEAGE_CHANGED`. `GET /sources/{id}/pulls`, `GET /pulls/{id}`.
  - `GET /pulls/{id}/events`: server-sent `pull.status`, `pull.progress` and `pull.error`
    (`EventPullStatus`, `EventPullProgress`, `EventPullError`, listed as `PULL_EVENTS` in the
    schema), resumable like the run events (AC-40). After a restart it sends only the terminal
    `pull.status`.
  - Connectors: `rest` (generic JSON or file APIs) and `n8n` (the executions of one workflow;
    docs/EVAL_CORE.md section 5).
- **Errors stored in `Pull.error`:** `EGRESS_REFUSED`, `PULL_TIMEOUT`, `PULL_LIMIT`,
  `PULL_TOO_LARGE`, `PULL_FORMAT`, `UPSTREAM_ERROR`; recovery and the janitor store
  `INTERRUPTED`, `COMMIT_INTERRUPTED` and `EXPIRED` in a pull's or snapshot's `error`.
  `BLOB_CORRUPTED` and `BLOB_MISSING` (500) report integrity failures.
- **Tests:** `test_service_pulls.py` (P2, P3, P5 to P8), `test_sources_rest.py`,
  `test_sources_n8n.py` (N1 to N4).

### AC-53 Discovery data from a snapshot

- **New route:** `PUT /adapter-drafts/{draft_id}/discovery-data/from-snapshot`, body
  `SnapshotId {snapshot_id}`: the committed snapshot's files become the draft's discovery
  data, as an upload of them would. 409 `SNAPSHOT_NOT_COMMITTED`.
- **Tests:** `test_discovery_api.py::test_discovery_data_from_a_snapshot`.

### AC-54 Configuration and start-up

- **New settings and flags:** `--data-root` (`$DATA_ROOT`, else `<repo>/var`),
  `--database-url` (`$DATABASE_URL`, required; PostgreSQL 16 or later), `--max-snapshot-mb`
  (renames `--max-upload-mb`; also bounds fixtures and adapter imports), `--max-file-mb`,
  `--staging-ttl-hours`, `--gc-interval-minutes`, `--keep-pull-snapshots`,
  `--max-concurrent-pulls`, `--pull-wall-seconds`, `--pull-max-mb`, `--http-timeout-seconds`,
  `--http-max-response-mb`, `--no-verify-blobs`, `--allow-private-hosts`,
  `--allow-insecure-http`. `SECRETS_KEY` is read from the environment only.
- **Removed:** `--no-local-paths` (`allow_local_paths`), the workspace, `--max-upload-mb`.
- **Start-up** runs in the application's lifespan, not in `create_app`: `create_app()` stays
  free of side effects, so `python -m service.openapi` needs neither a database nor a data
  root. At start the service takes `DATA_ROOT/.lock` (one process per data root), migrates the
  database, reads `SECRETS_KEY`, recovers interrupted pulls and commits, and starts the
  janitor.
- **Tools:** `python -m service.tools verify [--digests] | gc | import-n8n-snapshot` on a
  stopped service's storage (docs/STORAGE.md).
- **Tests:** `test_service_api.py` (config and environment), `test_service_tools.py`.

### AC-55 Contract and version

- `service.__version__` (`Health.api_version`, the OpenAPI `info.version`) is 0.3.0: a 0.2
  client that registers by path or reads `Dataset.source` breaks.
- **SV-06** keeps its frozen planning snapshot. The dataset operations `POST /datasets`,
  `POST /datasets/upload` and `DELETE /datasets/{id}` change on purpose (AC-51) and are left
  out of its byte comparison (`STORAGE_CHANGED`); every other operation of the snapshot is
  still byte-identical, and the new paths are exactly this section's.
- **Tests:** CT-02 lists every new route, its response model and its body
  (`test_service_contract.py`). `frontend/openapi.json` and both web apps' generated clients
  are regenerated.
