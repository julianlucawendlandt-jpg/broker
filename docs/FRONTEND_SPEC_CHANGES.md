# Frontend: spec change log

This log records every change made to *Frontend (TypeScript) specification for TDD* (Nov 13,
2026) while the app (`frontend/`) and its repository integration were built. It is kept by
hand, not in git.

The three backend additions the spec asks for (its section 10) are logged with the API, in
`docs/API_SPEC_CHANGES.md`, group D:

- AC-40, `?after=` on the event stream;
- AC-41, the code enums;
- AC-42, `n_runs` and `latest_run` on Dataset;
- AC-43, the version 0.2.0;
- AC-44, the contract-file command of R-7.

Each entry gives:

- the spec section;
- the original text, quoted exactly ("Was"), where the spec had one;
- the replacement ("Now");
- why it changed;
- the code and tests it affects.

Entries are in four groups:

- **A. Corrections.** The spec was wrong, contradicted itself, or could not be done as written.
- **B. Additions.** The spec was silent or open, and a rule is added.
- **C. Tests.**
- **D. Repository integration** (section 11).

## Status (Nov 13, 2026)

- **Code.** `frontend/`, in the layers of section 3:
  - `src/api` (port, errors, HTTP adapter, event source, generated client);
  - `src/domain`;
  - `src/state`;
  - `src/ui`;
  - `src/screens`;
  - `src/app` and `src/main.tsx`.

  ESLint enforces the layers (SB-01, SB-02).
- **Checks.** All pass:
  - `npm run typecheck`, `lint`, `format:check`;
  - `npm test`: 156 tests, with line coverage domain 100 %, api 98 %, state 98 %;
  - `npm run api:check`;
  - `npm run test:e2e`: 5 tests, against `python -m service --executor inline`.
- **Python side.** `test/test_repo_layout.py` (RI-01 to RI-10) passes, including the slow
  RI-05 and RI-08.
- **Open:**
  - The plain-language texts in `src/domain/verdicts.ts` (`LABEL_TEXT`, `MODIFIER_TEXT`,
    `REASON_TEXT`) still need the review by the owner of the statistics (spec section 10).
  - E2E-05 needs a slow run to test a reload mid-run (C-5).

---

## A. Corrections

### FC-01 Node 26, not 24

- **Section:** 11.2, R-3; 11.4, RI-02 and RI-03.
- **Was:** "`frontend/.nvmrc` contains the major version of the current Node LTS (`24`).
  `package.json` has `"engines": {"node": ">=24 <25"}`."
- **Now:**
  - `.nvmrc` is `26`.
  - `engines.node` is `">=26 <27"`.
  - RI-02 and RI-03 check 26.
- **Why:** the rule's intent is "the current Node LTS". On Nov 13, 2026 that is Node 26; 24 is
  in maintenance.
- **Code:** `frontend/.nvmrc`, `frontend/package.json`, `test/test_repo_layout.py`.

### FC-02 `toApiError` takes the response status

- **Section:** 4.3.
- **Was:** "`toApiError(x: unknown)` | A `Problem` body with a status → `ApiError` with the same
  fields · a network failure (`TypeError` from fetch) → status 0, code `NETWORK` · a non-JSON
  body → code `HTTP_<status>`, detail = first 200 characters of the body · an `ApiError` →
  itself".
- **Now:** `toApiError(x: unknown, status?: number)`.
  - A body that is not a Problem, given with the response's `status`, becomes code
    `HTTP_<status>`. JSON that is not a Problem counts as such a body, not only non-JSON.
  - Anything else (no status, not a TypeError: a bug or a parse failure) becomes status 0,
    code `UNEXPECTED`.
  - `ApiError.code` is typed as the Problem codes plus `NETWORK`, `UNEXPECTED` and
    `HTTP_${number}`.
- **Why:** a body alone does not carry its HTTP status, so `HTTP_<status>` needs it as an
  argument. Without the extra case, a value that matches no rule had no defined result.
- **Code:** `src/api/problem.ts`.
- **Tests:** `test/api/problem.test.ts` (CL-02).

### FC-03 `HttpAnalysisService` constructor

- **Section:** 4.4.
- **Was:** "Constructor `new HttpAnalysisService(baseUrl: string, fetchImpl = fetch)`."
- **Now:** `new HttpAnalysisService(baseUrl, fetchImpl?, openEvents?)`.
  - `fetchImpl` defaults to a call of `globalThis.fetch` made when a request is sent. Read at
    construction time, MSW's patched `fetch` would be missed.
  - `openEvents` creates the `EventSource`, so CL-06 can pass a mock.
  - `baseUrl` must end in `/api/v1`. The generated SDK's URLs already contain that prefix, so
    the client is built on the base's origin.
- **Code:** `src/api/http-service.ts`.
- **Tests:** CL-03 to CL-06.

### FC-04 The event source ends with ERROR in two more cases

- **Section:** 4.5.
- **Was:** "More than 5 failed reconnects within 30 s → close, `onClosed('ERROR')`."
- **Now:** `onClosed('ERROR')` also follows:
  - an `error` while `readyState` is CLOSED (the browser itself gave up, e.g. on an HTTP error
    status, and will not reconnect);
  - an event whose `data` is not JSON.
- **Why:** in both cases no further event can arrive, and the hook would wait forever instead
  of falling back to polling.
- **Code:** `src/api/events.ts`.
- **Tests:** `test/api/events.test.ts` (CL-06).

### FC-05 `?after=` is used

- **Section:** 4.5.
- **Was:** "Until then the frontend reconnects without it and drops events with
  `id <= lastSeen`."
- **Now:** a subscription with `afterId > 0` opens `…/events?after=<afterId>` (API AC-40).
  Ids at or below the last delivered one are still dropped.
- **Code:** `src/api/events.ts`.
- **Tests:** CL-06 ("resumes with ?after=").

### FC-06 `useRunProgress` replays the whole log

- **Section:** 6.3 (`useRunProgress`); 6.2 (`['runs', id]`); 5.4.
- **Was (6.3):** "Starts from `fromRun(getRun)`; while the run is not terminal, subscribes
  with `subscribeRunEvents` and folds events with `applyEvent`. […] On a terminal status,
  closes the subscription and invalidates `['runs', …]`."
- **Was (6.2):** "`['runs', id]` | `Run` | every status event (set directly from the event, no
  refetch)".
- **Now:**
  - The hook subscribes from the start of the log (no `afterId`) and folds every event onto
    `beforeEvents(run)`. This is `fromRun(run)` with `tasksDone` and `specsDone` set to 0,
    because the log counts every task again.
  - It subscribes for terminal runs too. The service replays the closed log, so a FAILED run
    opened later still shows its task list.
  - Each `run.status` is written into `['runs', id]` without a refetch, as specified.
  - On a terminal status, the run itself is also refetched. The run DTO's `finished_at`,
    `error` and progress then come from the server.
  - On a terminal status, the dataset views are refreshed besides the run lists (B-6).
  - In polling mode (after `onClosed('ERROR')`), each polled run is merged with
    `syncWithRun`. That takes the polled status and error, and never lowers the counts.
- **Why:**
  - Starting from `fromRun` of a run opened mid-run would count the replayed tasks twice.
  - Without a replay, the task list of a page opened mid-run would be empty.
- **Code:** `src/domain/progress.ts` (`beforeEvents`, `syncWithRun` added),
  `src/state/hooks.ts`.
- **Tests:** PR-01 to PR-04, HK-01 to HK-03.

### FC-07 `fmtNum` shows integers as they are

- **Section:** 5.1.
- **Was:** "else `digits` significant digits, trailing zeros kept".
- **Now:**
  - An integer below 1e4 is shown as it is ("18", not "18.0").
  - When `toPrecision` itself switches to an exponent below 1e4 (e.g. 123.4 with 2 digits),
    the rounded value is shown as a plain number ("120").
  - The RE-03 cases are unchanged.
- **Why:** counts ("18 tasks", replicate numbers in tables) read wrongly as "18.0".
- **Code:** `src/domain/real.ts`.
- **Tests:** `test/domain/real.test.ts`.

### FC-08 `compareCells` orders booleans and lists too

- **Section:** 5.2.
- **Was:** "Total order for sorting: `null` last, `NaN` after numbers, `-Infinity` < numbers <
  `Infinity`, strings by `localeCompare`".
- **Now:** the order of kinds in a mixed column is: numbers (−∞ … ∞), NaN, booleans (false
  before true), strings, lists (by their `;`-joined text), null.
- **Why:** `parseCell` and `LIST_COLUMNS` produce booleans and lists, so the spec's order was
  not total.
- **Code:** `src/domain/tables.ts`.
- **Tests:** TB-02.

### FC-09 `settingsSchema` needs the dataset

- **Section:** 5.5.
- **Was:** "`settingsSchema(adapter)`" … "`hypotheses` non-empty and a subset of
  `ds.hypotheses`".
- **Now:**
  - The schema is `settingsSchema(adapter, ds)`.
  - Each field accepts its value or the form's text for it (lists comma-separated, objects as
    JSON) and parses it with a preprocess step.
  - `int|null` accepts an empty field as null; `str|null` does the same.
- **Why:** the subset rule needs `ds`.
- **Code:** `src/domain/settings.ts`.
- **Tests:** ST-02.

### FC-10 The power chart's dashed rule is the power target

- **Section:** 5.7, `powerCurve`.
- **Was:** "dashed rule at `threshold`".
- **Now:**
  - `powerCurve(rows, hypothesis, powerTarget?)` draws the dashed rule at `powerTarget` (the
    run's `power_target` setting), when given.
  - `threshold` is shown in the tooltip.
- **Why:** the `power` table's `threshold` is the test's critical value, the `1 − alpha`
  quantile of the null statistics (`core.power.threshold`), not a power. A rule at it on the power axis (0 to 1) would mean nothing.
- **Code:** `src/domain/charts/powerCurve.ts`, `src/screens/run/PlotsTab.tsx`.
- **Tests:** CH-01, `charts.test.ts` ("the power target rule is drawn only when given").

### FC-11 The fixtures script needs a running service

- **Section:** 9, Fixtures; 11.2, R-12.
- **Was (9):** "`npm run fixtures` starts the service (inline executor), registers TinyRibo,
  previews `{}`, runs it to SUCCEEDED, and saves every response plus the full event log under
  `test/fixtures/tiny_ribo/`."
- **Was (R-12):** "No npm script contains `..` or invokes Python".
- **Now:** `npm run fixtures` expects the service at `API_BASE_URL` (default
  `http://127.0.0.1:8765/api/v1`, started with `--executor inline`).
  - It registers `test/data/tiny_ribo`, previews `{}` and `{hypotheses: ["AUG"]}`, and runs
    the dataset to SUCCEEDED.
  - It also saves a 422 problem (`test/data/tiny_ribo_rna`: adapter "rna") and the dataset
    with its run.
  - Then it deletes the dataset again.
  - Saved responses are normalised: local paths become `/data/…`, ids are numbered per prefix
    (`ds_000000000001`, `run_000000000001`), and times are fixed. Two captures give identical
    bytes, and no fixture contains a local path.
- **Why:** R-12 forbids npm starting Python. Normalising keeps the fixtures independent of the
  machine and the clock.
- **Code:** `frontend/scripts/fixtures.mjs`, `frontend/test/data/`,
  `frontend/test/fixtures/tiny_ribo/`.

### FC-12 Playwright does not start the service

- **Section:** 10, step 7; 11.2, R-5 and R-13.
- **Was (10):** "End-to-end; E2E-01 to E2E-05 in CI against the service started by the test
  runner."
- **Was (R-5):** "`test:e2e` | Playwright; expects the service on 8765".
- **Now:** as R-5 and R-13 say:
  - Playwright starts only the Vite dev server (`webServer`).
  - The service must already run on 8765. The CI job `e2e` starts it, and `e2e/support.ts`
    fails with the command to start it if it is not running.
- **Why:** the two places contradicted each other, and R-12 decides.
- **Code:** `frontend/playwright.config.ts`, `frontend/e2e/`, `.github/workflows/ci.yml`.

### FC-13 The upload test uses a stand-in XMLHttpRequest

- **Section:** 9.1, CL-05; 2 ("HTTP fakes | MSW").
- **Now:** CL-05 runs in Node with a stand-in `XMLHttpRequest`. The stand-in records the
  `FormData` it is sent and answers as the test says. The other contract tests use MSW.
- **Why:** MSW's XHR interception cannot read jsdom's `FormData`. Node's `FormData` is
  complete, but Node has no `XMLHttpRequest`.
- **Code:** `test/api/upload.test.ts`.

### FC-14 The tables tab lists what `useTables` returns

- **Section:** 7.7, Tables tab.
- **Now:**
  - The selector lists the tables `useTables` returns, with their row counts. The service
    lists exactly the 12 `TableName` values.
  - `?table=` selects one of them; the default is `verdicts`.
- **Why:** screens may import the port only for types (SB-01), so the runtime `TABLE_NAMES`
  list is not available there.
- **Code:** `src/screens/run/TablesTab.tsx`.

### FC-15 Deleting a dataset with an active run

- **Section:** 7.2; 8.
- **Was (7.2):** "A 409 `CONFLICT` shows “A run of this dataset is still active” and leaves
  the row."
- **Was (8):** "409 `CONFLICT` | Cancel, delete | Toast with the server's `detail`; data
  refetched".
- **Now:**
  - Delete shows 7.2's sentence in a toast. Cancel shows the server's `detail` in a toast.
  - Both refetch the affected views.
  - Any other error of either action shows a `ProblemPanel`.
- **Why:** the two sections disagreed for delete. 7.2 is the more specific one.
- **Code:** `src/screens/DatasetList.tsx`, `src/screens/run/RunView.tsx`.

### FC-16 Screens: one file per route

- **Section:** 2, folder layout ("screens/ one folder per route").
- **Now:**
  - Each route is one file in `src/screens`.
  - RunView, which is made of seven files, has the folder `src/screens/run/`.
  - Shared parts are in `src/screens/common.tsx` (NotFound, the load-failure view, time
    format) and `src/screens/RouteError.tsx`.
- **Why:** a folder per single-file screen adds only nesting.

### FC-17 Dropped units at scale

- **Section:** 7.4, the dataset's QC ("dropped units grouped by reason").
- **Was:**
  - `dropsByReason` copied a reason's id list on every drop. That is quadratic in the drops.
  - The table listed every unit id of a reason in one cell.
- **Now:**
  - Grouping is linear, and the screen memoises it.
  - At most 20 ids are listed per reason, then "… and N more". The count column still gives
    the total.
- **Why:** the GSE114002 MPRA dataset drops about 270,000 leaders, 166,851 of them as
  SUBSAMPLED. After a successful upload, the dataset page froze the browser tab while
  grouping, so the upload screen seemed to hang at "Uploading…".
- **Code:** `src/domain/qc.ts`, `src/screens/DatasetDetail.tsx`; the test fake gained
  `FakeAnalysisService.withDatasets`.
- **Tests:** QC-02 (200,000 drops are grouped in under a second); DatasetDetail "lists at
  most 20 unit ids per drop reason".

---

## B. Additions

### B-1 Stack versions

- **Section:** 2.
- **Now:** every version is exact (R-4). The package manager is `npm@11.20.0`.
  - **Runtime:**
    - react and react-dom 19.3.1;
    - react-router 7.18.5;
    - @tanstack/react-query 5.107.1;
    - @tanstack/react-table 8.21.3;
    - react-hook-form 7.92.0 with @hookform/resolvers 5.9.2;
    - zod 4.6.7;
    - vega 6.4.0, vega-lite 6.5.0, vega-embed 7.3.0;
    - react-vega 8.0.0.
  - **Build and lint:**
    - typescript 6.0.3;
    - vite 7.3.8 with @vitejs/plugin-react 5.2.0;
    - eslint 10.14.0 with typescript-eslint 8.72.2, eslint-plugin-boundaries 5.4.0,
      eslint-plugin-react-hooks 7.1.1 and eslint-config-prettier 10.1.8;
    - prettier 3.10.1;
    - @hey-api/openapi-ts 0.99.0.
  - **Tests:**
    - vitest 4.1.12 with @vitest/coverage-v8;
    - jsdom 31.0.1;
    - Testing Library (react 16.3.3, dom 10.4.2, user-event 14.6.10, jest-dom 7.0.1);
    - msw 2.15.0;
    - @playwright/test 1.65.0;
    - ajv 8.20.0, used by CH-01 to validate against Vega-Lite's schema.
- **Notes:**
  - `@hey-api/client-fetch` is part of `@hey-api/openapi-ts` since 0.73 and is not installed
    separately. `-c @hey-api/client-fetch` in `api:gen` still selects it.
  - TypeScript is 6.0, not 6.1, because typescript-eslint supports versions below 6.1.
  - Fields that have a default in the OpenAPI schema are optional in the generated types (for
    example `Run.error`, `Progress.tasks_done`). The code reads them with `?? default`. The
    service could mark them required in its response schemas; that is an API change, not
    made.

### B-2 Additions to the port

- **Section:** 4.2.
- **Now** `src/api/service.ts` also exports:
  - the remaining DTO types (DropInfo, HypothesisInfo, QcInfo, ReadsInfo, ReplicateInfo,
    RunRef, SettingInfo, SpecInfo, the event data types);
  - the code enums (VerdictLabel, Modifier, SkipReason);
  - `RunStatus`, `TaskStatus`, `Real`;
  - `TABLE_NAMES` (the `TableName` union as a list), `RunEventType` and `UploadFile`.
- **Code:** `src/api/service.ts`.

### B-3 Two sets of terminal statuses

- **Section:** 3, 4.5, 5.4.
- **Now:** `src/api/events.ts` and `src/domain/progress.ts` each define the three terminal
  statuses.
- **Why:** the layers may not share runtime code: the adapter may not import the domain, and
  the domain may not import the adapter. A test of each file pins the set.

### B-4 Domain additions

- **Section:** 5, 8.
- **Now:**
  - `progress.ts`: `beforeEvents`, `syncWithRun` (FC-06).
  - `tables.ts`:
    - `SOURCE_TASK` maps each result table to the core task that fills it, as in
      `data.export.BUILDERS` (dispersion T3, transfer T4, nulls T5, forecast T6, power T7,
      resolution T8, identifiability T9, verdicts T10, design T11).
    - `skippedReasons(table, tasks)` gives the reasons of the empty-table state of section 8,
      read from the `tasks` table.
  - `upload.ts`:
    - `relativeToFolder` removes the chosen folder's own name, which both the folder picker
      and a dropped folder put first.
    - `hasRootManifest`.
  - `settings.ts`: `formatValue`, `toFormValues`, `readOnlyKeys`, `stableJson`.
  - `charts/common.ts`: `finiteRows`, `droppedNote`, `ofHypothesis`.
- **Tests:** `test/domain/*.test.ts`.

### B-5 `useSpecPreview` returns its settling state

- **Section:** 6.3.
- **Now:** `useSpecPreview(id, settings, enabled)` returns `{query, settling}`.
  - `settling` is true while a change waits out the 400 ms.
  - The first request also waits 400 ms.
  - While a new preview loads, the previous one stays (`keepPreviousData`).
  - The query key holds `stableJson` of the diffed settings, which is the spec's
    `settingsHash`.
- **Why:** the panel dims the old preview while a change is pending, not only while it loads.
- **Tests:** HK-06.

### B-6 Run changes refresh the dataset views

- **Section:** 6.2.
- **Now:** run create, cancel and a terminal status also invalidate `['datasets']` and
  `['datasets', id]`.
- **Why:** they show `n_runs` and `latest_run` (API AC-42).
- **Code:** `src/state/hooks.ts` (`refreshRunViews`).

### B-7 Shared components beyond the table of 7.8

- **Section:** 7.8, 8.
- **Now** `src/ui` also has:
  - `Tabs`: WAI-ARIA tabs with arrow keys.
  - `JsonTree`: the record tab's tree.
  - `InfoChip`: modifier chips, with the text as tooltip.
  - `Skeleton`, `Spinner`, `ProgressBar`.
  - `ToastProvider` with `useToast`.
  - `copyText`, `downloadText`.
  - `useTheme` and `CHART_CONFIG`.
- **Changes to the listed components:**
  - `ProblemPanel` takes any value with `status`, `code`, `title`, `detail?` and `problems?`:
    an `ApiError`, or the `Problem` of a failed run.
  - `DataTable`:
    - a first click sorts ascending for every column kind;
    - it takes `initialFilter` (the verdict card's link) and `actions` (the toolbar buttons);
    - it states that sorting and filter apply to the loaded page only.
- **Chart theme:** the validated reference palette, separately for light and dark.
  - Categorical hues in a fixed order.
  - Text in text tokens.
  - A recessive grid and 2 px lines.
  - The dark theme follows the OS setting, or `data-theme` on `<html>`.

### B-8 Screen details the spec left open

- **Section:** 7.
- **Now:**
  - **DatasetList:** the row menu is one **Delete** button per row.
  - **AddDataset:**
    - the uploads-only state after a 403 is kept in `sessionStorage` (the "session" of 7.3);
    - a dropped folder is read with `webkitGetAsEntry`.
  - **DatasetDetail:**
    - the reads table adds the `assigned_share` column, from `readBuckets`;
    - the run list shows the created and finished times.
  - **RunSetup:**
    - Settings outside the six groups of 7.5 (for ribo: `n_folds`, `min_total`, `metric`) go
      to an **Other** group.
    - A field counts as changed when its parsed value differs from the manifest's, or when its
      text does not parse and differs from the manifest's text. An invalid edit can therefore
      be reset.
    - Each spec in the preview also shows its number of tasks.
  - **RunView:**
    - A verdict card links to its hypothesis's rows of `transfer` and `nulls` (the tables tab,
      filtered by the hypothesis).
    - The plots tab keeps the chosen hypothesis in `?h=`.
    - The record tab's download writes the record as indented JSON.
  - **Routes:** unknown paths render NotFound inside the layout. Every screen shares one error
    boundary below the header.
  - **Times** are shown in the browser's locale.
  - **Configuration:** `VITE_API_BASE_URL` is resolved against the page's origin, so a
    relative base works.

### B-9 Lint configuration

- **Section:** 9.5.
- **Now:**
  - `eslint.config.js` exports `architecture` and `stateOnly`, which the SB tests probe;
    `eslint.config.d.ts` types them.
  - Plain JavaScript (`scripts/*.mjs`, configs) is linted without type information.
  - `@typescript-eslint/require-await` is off under `test/`: the fake's methods are `async`
    so that what they throw arrives as a rejection, as over HTTP.
  - `DataTable` disables one React Compiler hint (`react-hooks/incompatible-library`) for
    TanStack Table. There is no compiler in this build.

### B-10 Stored adapters in the API

- **Section:** 4.2 (the port), 11 (contract and fixtures). The backend change is
  `docs/ADAPTER_BUILDER_SPEC_CHANGES.md`, AB-22 (in the API log, AC-45).
- **Now:**
  - The adapter routes return `StoredAdapterInfo`, and the schema no longer has `AdapterInfo`.
    The port defines `AdapterInfo` as `StoredAdapterInfo`, so the screens are unchanged; they
    read only the `AdapterInfo` fields.
  - `src/api/generated` is regenerated.
- **Fixtures.** The fixtures are recaptured:
  - `dataset.json` and `dataset_with_run.json` gain `warnings: []`;
  - `adapters.json` gains the adapter kinds and lists `mpra_polysome`. It predated that
    adapter.
  - `record.json` gains `definition_hash: null`;
  - `problem_manifest_invalid.json` names both known adapters.
- **Tests.** CL-02 expects the recaptured message.
- **Running the tests on Windows.** Vitest must start from a path with an upper-case drive
  letter (`C:\...`). From `c:\...`, it loads its runner twice and every file fails with
  "Vitest failed to find the runner".

---

## C. Tests

### C-1 Where the tests are

- **Now:** under `frontend/test/`, mirroring `src/`:
  - `api/`, `domain/`, `lint/`: Node;
  - `state/`, `ui/`, `screens/`: jsdom, with `test/setup-dom.ts`.

  Shared helpers:
  - `fake-service.ts` and `msw/handlers.ts`;
  - `tiny-ribo.ts` (the typed fixtures);
  - `render.tsx`: the real routes on a memory router, and hooks inside the providers.

### C-2 The fake's controls

- **Section:** 4.6.
- **Now,** besides `advance` and `failNext`:
  - `empty()`, `tinyRibo()`, `finishedRunId`;
  - `scriptNextRun(events)`, e.g. `failedLog()` for SC-08;
  - `failStream(runId)`, for HK-03;
  - `setTable`, `setPreview`;
  - `openSubscriptions`;
  - `calls` and `callsOf`.

  `failNext` takes an `ApiError` or a `Problem` DTO.

### C-3 Charts in jsdom

- **Now:** the jsdom tests replace `react-vega` with a stand-in that renders the given spec as
  `data-spec`.
- **Why:** jsdom cannot lay out Vega's SVG. SC-04 reads the stand-in's spec to count the bars.
  The real rendering is covered by E2E.

### C-4 Tests added beyond section 9

- **Domain:**
  - `upload.test.ts`;
  - `skippedReasons`;
  - the unknown-setting-type guard of `settingsSchema`.
- **Components:** HashText; ConfirmDialog (focus trap, Escape).
- **Screens:**
  - delete with a 409;
  - the 403 uploads-only state for the session;
  - a successful folder upload;
  - an `INVALID_SPEC` preview;
  - the empty-table reason;
  - the verdict card's link to its rows;
  - the plots and record tabs.
- **Boundaries:** SB-01 to SB-03 lint small sources placed in each layer, both forbidden and
  allowed imports. SB-03 also runs `tsc --noEmit`.

### C-5 E2E-05 with the inline executor

- **Section:** 9.6, E2E-05.
- **Was:** "Reload the browser on `/runs/<id>` mid-run (process executor, slowed job) →
  progress continues from the server's state and finishes."
- **Now:**
  - The test reloads `/runs/<id>` right after **Start run**. It checks that the page then
    shows the server's state: the two verdict cards and SUCCEEDED.
  - With the inline executor (CI, R-13), the run may have finished before the reload.
  - The service has no way to slow a job, so a reload mid-run is tested only when the service
    runs with `--executor process` and TinyRibo takes long enough.
  - The replay after a reload is also covered by HK-01 and HK-02 on the fake.

### C-6 Timeouts

- **Now:**
  - CL-01's two tests run the generator and may take up to 60 s each.
  - In jsdom, `findBy…` and `waitFor` wait up to 3 s. The preview alone waits 400 ms before it
    asks.

---

## D. Repository integration

### D-1 uv instead of pip

- **Section:** 11.2, R-6, R-11 and R-13; 11.4, RI-05.
- **Was (R-11):**
  ```make
  install:  ; pip install -e ".[service,dev]" && cd frontend && npm ci
  ```
  (and `python …`, `pytest` in the other targets).
- **Now:**
  - The Makefile and CI use uv, which manages the Python side (`uv.lock`):
    - `uv sync`;
    - `uv run python -m service`;
    - `uv run python -m service.openapi --out …`;
    - `uv run pytest`.
  - The test tooling (`httpx` and the others) is in the `dev` dependency group, not in a
    `dev` extra.
  - RI-05 builds its fresh environment with `uv venv` and `uv pip install .` (no extras).
- **Code:** `Makefile`, `.github/workflows/ci.yml`, `test/test_repo_layout.py`.

### D-2 CI

- **Section:** 11.2, R-13.
- **Now** `.github/workflows/ci.yml`:
  - A `changes` job (`dorny/paths-filter`) decides whether `python` and `frontend` run.
  - `python` runs `uv sync --locked` and `uv run pytest`.
  - `frontend` runs `npm ci`, then typecheck, lint, format:check, test and build.
  - `contract` runs on every push. It ends with
    `git diff --exit-code -- frontend/openapi.json frontend/src/api/generated`.
  - `e2e` runs manually and on `main`. It starts the service in the background, waits for
    `/health`, installs Chromium and runs `npm run test:e2e`.
- **Why the `python` job runs only the tests:** there were no Python CI jobs before. Today
  `ruff check src test` reports 166 findings and `mypy` 291 errors, mostly in code this work
  did not touch, so neither can be a passing job yet.

### D-3 Repository tests

- **Section:** 11.4.
- **Now:**
  - The file is `test/test_repo_layout.py`, not `tests/…`: the repository's tests live in
    `test/`.
  - "In the repository" means the files `git ls-files --cached --others --exclude-standard`
    lists: tracked and untracked, without git-ignored ones such as `node_modules`.
  - RI-07 looks for `npm` and `npx` as commands (`npm run`, `npm ci`, `npm install`) and for
    `npm`, `npx` or `node` as quoted program names. The test file itself, which names them, is
    left out.
  - RI-05 and RI-08 are marked `slow`.
- **Other files:**
  - `.gitignore` has the six entries of R-9.
  - `.dockerignore` contains `frontend/`; there is no Dockerfile.
  - `pyproject.toml` excludes `frontend` from the sdist (R-8). The wheel lists its packages
    explicitly.
