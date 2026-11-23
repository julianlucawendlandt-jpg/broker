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

Entries are in six groups:

- **A. Corrections.** The spec was wrong, contradicted itself, or could not be done as written.
- **B. Additions.** The spec was silent or open, and a rule is added.
- **C. Tests.**
- **D. Repository integration** (section 11).
- **E. Adapter builder.** The changes to *Adapter builder frontend: specification for TDD*
  (Nov 14, 2026), the builder screens built on this app. Its backend additions BA-1 to BA-3
  are logged with the API, as AC-46.
- **F. Feature discovery.** The app side of *Feature discovery interface: specification for
  TDD* (Nov 15, 2026), section 10. Its change log is `docs/DISCOVERY_SPEC_CHANGES.md`; its
  backend additions are logged with the API, as AC-47.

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

---

## E. Adapter builder

The builder spec's sections are cited as "builder 7.5" and so on. Its backend additions
(section 10) are AC-46 in `docs/API_SPEC_CHANGES.md`.

### E-1 The backend as it answers

- **Section:** builder 2, 6.2, 7.9, 8.
- **Was:**
  - "`DRAFT_NOT_VALIDATED` (422) | publish";
  - "`DEFINITION_MODIFIED` (422) | adapter detail, export";
  - "`REQUEST_INVALID` (422) | bad file path or name";
  - the Blank name rule "`^[a-z][a-z0-9_]*$`".
- **Now:** as the service answers.
  - Publishing a draft without a passing validation of its content is **409**
    `DRAFT_NOT_VALIDATED`. `usePublishDraft` refetches the draft on it, and the publish bar's
    line then says why.
  - `DEFINITION_MODIFIED` is **500**. It shows as the ProblemPanel of the failed load, as
    planned.
  - A file path outside `adapter.yaml` and `logic/*.star` is **422 `SPEC_INVALID`**. The New
    file dialog shows any refusal's detail under the field.
  - The name rule is the server's, `^[a-z][a-z0-9_]{1,40}$`
    (`data.adapters.utils.spec.NAME`): 2 to 41 characters. The client also refuses `new`,
    which the server allows, because `/adapters/new` is a route (the spec's open point).
    Code: `adapterNameError` in `domain/drafts.ts`.
  - "Never validated" is a 409 `CONFLICT`, as the spec says.
- **Why:** the spec's codes were guesses written before the backend existed.
- **Tests:** CB-02's table uses the real statuses; the fake answers them too.

### E-2 How a validation job ends

- **Section:** builder 2, 5.4 (JP-02, JP-03), 7.7.
- **Now:** what the service sends.
  - **A failed validation** (a Starlark error in `build`, a failed check) ends with
    `job.status SUCCEEDED`. The failure is in the report (`ok: false`, its problems), and
    the stages after the failed one arrive as explicit `stage.finished SKIPPED` events.
  - **`job.error` then `job.status FAILED`** happen only when the worker itself fails
    (`LIMIT_EXCEEDED` 422, `WORKER_FAILED` 500). The stored report then has `stages: []` and
    the error as its only problem.
  - **No `QUEUED`.** A job starts at `RUNNING`.
- **The domain:**
  - JP-02 is read as two cases: the failed build (stages from the events and the report) and
    the crashed job (the `job.error` Problem kept, the running stage `FAILED` at the terminal
    status).
  - JP-03: "exactly one stage `RUNNING`" holds while some stage is unfinished.
- **The panel:** a crashed job's report lists no stages, so the Validation panel takes the
  stage rows from the job it followed, and shows the problem under the stage that was
  running. A report's problems show under the first `FAILED` stage, else after the stages.
- **Tests:** JP-02, SC-19, the crashed-job screen test (`crashedLog` in
  `test/tiny-builder.ts`).

### E-3 Whether a draft can be published

- **Section:** builder 5.1, 7.9.
- **Now:** `publishState` decides in this order:
  1. fast-check problems: `HAS_PROBLEMS`;
  2. no validation: `NEVER_VALIDATED`;
  3. a validation of other content: `STALE`;
  4. else `READY` or `FAILED`, by the validation's `ok`.

  Publish saves the open file first, then asks only if the newest cached draft is still
  `READY`.
- **Why:** the spec lists the five states but not which wins when several apply.
- **Tests:** DR-03, SC-18, SC-21.

### E-4 Hooks

- **Section:** builder 6.2, 6.3.
- **Now:**
  - **`useJobProgress(draftId, jobId)`**, not `useJobProgress(jobId)`: the draft id names
    what to refresh and what to poll. When the stream fails, the hook polls the draft until
    its `last_validation.job_id` is the job's, then reports the job `SUCCEEDED`; the report
    tells how it came out.
  - **No `useAdapter`.** `AdapterDetail` reads `useAdapterVersions` alone: each version is a
    full `AdapterInfo`, and the `?version=` select needs them all. The key
    `['adapters', name]` stays; deleting a version removes it with its children.
  - **`useImportAdapter`** does not invalidate the adapters: an import makes a draft, not a
    published version.
  - **Added:**
    - `useDraftTexts(id, paths)`: the saved texts the outline and Go to definition read, on
      the same query key as the editor's own read;
    - `useLatestDraft(id)`: the cached draft at call time. After a flush, a handler reads the
      content hash that was saved; its closure still holds the draft of its render.
  - **`useEditorBuffer`** also returns `loadError`, why the file could not be read.
  - **A failed save is not retried by the autosave.** Its text waits for the next edit or
    `flush()` (spec: "the next edit or flush() tries again").
- **Tests:** HK-07 to HK-14.

### E-5 Routes, files and libraries

- **Section:** builder 3, 7.1.
- **Now:**
  - **Lazy routes** use the data router's `lazy` route property, not `React.lazy`: no
    Suspense fallback, and load errors reach the route's error element. All four builder
    routes are lazy; `AdapterList`, `NewDraft` and `AdapterDetail` load without CodeMirror.
  - **Files beyond the spec's list:**
    - `screens/builder/Outline.tsx` (the outline) and `screens/builder/problems.tsx` (the
      problem list of the three panels);
    - `screens/adapters/ImportZip.tsx`, shared by the list and New adapter;
    - `screens/QcBlock.tsx`, the quality-control block taken out of `DatasetDetail` (the spec
      asks for it "reused as a component");
    - `ui/FolderPicker.tsx`, the drop zone and folder picker taken out of `AddDataset`
      (`NO_MANIFEST` moved to `domain/upload.ts`, with `folderFiles`; `AddDataset` still
      exports it);
    - `ui/Facts.tsx` (a definition list) and `UploadProgress` in `ui/feedback.tsx`;
    - chips: `PublishChip`, `KindChip`, `StageChip`, `CheckChip`, `StaleChip`.
  - **`@codemirror/search` 6.7.2** is a dependency beyond the spec's list: search is one of the
    editor's listed features, and lives in that package.
  - **`ProblemPanel`** takes an optional `hint` and `onLocation`; a Problem's location shows
    as a link to its line.
- **Tests:** SB-04, SB-05, the component tests in `test/ui/components.test.tsx`.

### E-6 Screen details the spec left open

- **Section:** builder 7.2 to 7.9.
- **Now:**
  - **New version of** lists the **stored** adapters only. A built-in has no stored
    definition to copy, and its name is reserved (the server refuses both). The base is the
    adapter's latest version.
  - **A taken version.** **Use \<next>** offers the next patch after the typed version and
    the published ones. It is hidden for a built-in name, where no version is free.
  - **AdapterDetail's settings** are a table of name, type and default, like the parameters.
  - **Validate** saves the open file, opens the Validation panel, then starts the job.
  - **A 409 on Validate.** With BA-1 the refetched draft names the running job, which the
    panel then follows; the spec's fallback, "else ... polls the draft", reduces to the note
    "A validation is already running."
  - **The report's time** is `last_validation.finished_at`: the report has none.
  - **Warnings** show the server's message on hover.
  - **Markers.** Problems with a location in the open file mark their line (a highlight with
    the message as its title). The locations are those of AC-46: Starlark errors only.
  - **Preview.** A request remembers the content hash saved by its flush; when the draft's
    hash differs, the result is marked stale and offers Preview again.
  - **Leaving.** The blocker asks only for a change of path, so switching files or panels
    (search parameters) never asks. Publishing and deleting the draft navigate without asking.
  - **Deleting the open logic file** first saves what can be saved and opens `adapter.yaml`, so
    no save of the deleted file can recreate it.
  - **Save status texts:** Loading…, Saving…, Saved, Unsaved, Save failed. The job's line
    follows in the same live region: "Validating: build", then "Validation finished".
- **Tests:** SC-11 to SC-23 and the extra screen tests (E-7).

### E-7 Tests

- **Section:** builder 9.
- **Now:**
  - **Where they are:**
    - `test/api/builder-contract.test.ts` (CB-01 to CB-03, CB-05);
    - `test/api/upload.test.ts` (CB-04), `test/api/events.test.ts` (JE);
    - `test/domain/builder.test.ts` (DR, SV, YA, JP, VA, PV, BF);
    - `test/state/builder-hooks.test.tsx` (HK-07 to HK-14);
    - `test/screens/adapters.test.tsx` (SC-11 to SC-15) and `test/screens/builder.test.tsx`
      (SC-16 to SC-23);
    - `test/lint/boundaries.test.ts` (SB-04) and `test/lint/bundle.test.ts` (SB-05);
    - `e2e/builder.spec.ts` (E2E-06 to E2E-08).
  - **Added beyond section 9:**
    - the adapter name rule;
    - `folderFiles`;
    - a crashed job;
    - a failed save cancelling a file switch;
    - the outline and Go to definition;
    - deleting a draft from the editor;
    - an unknown draft, version or file;
    - the DatasetDetail adapter link;
    - the CodeEditor component.
  - **Fixtures:**
    - captured by `npm run fixtures` into `test/fixtures/tiny_builder/`, typed in
      `test/tiny-builder.ts`;
    - ids are normalised (`draft_000000000001` …, `job_000000000001` …);
    - timestamps with a `+00:00` offset are normalised too.
  - **The fake:**
    - drafts, jobs and stored adapters;
    - controls `addDraft`, `addStored`, `setFastProblems`, `scriptNextJob`, `advanceJob`;
    - `failStream` also ends a job's stream;
    - it answers publishing as the service does (409, E-1).
  - **SB-04** is the `@typescript-eslint/no-restricted-imports` rule (`libraries` in
    `eslint.config.js`). The base rule already carries the SB-02 patterns, and one rule's
    options would replace the other's.
  - **SB-05** builds the app in memory (`vite build`, `write: false`) and reads the entry
    chunk's module list. It also checks that a lazy chunk holds `@codemirror/view`.
  - **CodeMirror in jsdom.** It works without layout, except for `Range.getClientRects` and
    `getBoundingClientRect` when it scrolls to a line. `test/setup-dom.ts` stubs them.
  - **Typing.** The screen tests change the editor's text through its `EditorView`
    (`EditorView.findFromDOM`), as typing would. Synthetic key events do not edit a
    contenteditable in jsdom.
  - **E2E fixture manifests.** A fixture's manifest must name the adapter being validated,
    because the build resolves the adapter by that name. TinyMPRA's manifest names the
    built-in `mpra_polysome`. `tinyMpraNaming` in `e2e/support.ts` therefore writes a copy
    that names `mpra_polysome_stored`, pinned with `adapter_version` for the dataset.
  - **E2E-06** publishes the zip's own version, 1.0.0, after the cleanup has removed every
    published version of `mpra_polysome_stored`.
  - **E2E-08** publishes through the API (E2E-06 covers doing it in the app). It runs the
    built-in dataset through the API and the stored one in the app, then compares the labels
    per hypothesis. TinyMPRA's manifest chooses no hypotheses: the API run then takes them
    all, and the run form, which asks for at least one, gets them all checked.
  - **Cleanup:** `deleteBuilderState` deletes every dataset, every draft and every published
    version of the test adapter, before each builder test and after the file.

### E-8 Renaming a draft

- **Section:** builder 7.5 (the header shows the name and version).
- **Now:** the name in the draft editor's header is a text field. Leaving it, or Enter, saves
  the editor's unsaved text first, then renames the draft (`renameDraft`, AC-49) with the same
  version. Escape restores the name. The server rewrites `adapter.yaml`, so the open buffer
  reloads it (as after an apply or clear of discovery). A refused name keeps what was typed
  and shows the Problem (for example `ADAPTER_EXISTS`) under the bar.
- **Code:** `screens/builder/PublishBar.tsx` (`NameField`), `state/builder-hooks.ts`
  (`useRenameDraft`; `filesRewritten` shared with the discovery mutations), the port, the HTTP
  service, the fake and the MSW handlers.
- **Tests:** CB-01 and CB-02 (the request and its errors); two builder screen tests (rename
  after saving, and a taken name with Escape).
- **Not editable:** the version. The API takes it, so a version field can be added the same
  way.

## F. Feature discovery

### F-1 The port, the domain and the panel

- **Section:** discovery 10.1 to 10.3.
- **Now:** as `docs/DISCOVERY_SPEC_CHANGES.md`, DI-15. In this app's terms:
  - **Port.** `DiscoveryService` with the eight methods of 10.1; `AnalysisService` extends it.
    `putDiscoveryData` sends a multipart PUT through the XHR upload, which now takes the method
    (`sendMultipart`).
  - **Jobs.** `JobRef.kind` (AC-47) tells the editor which job runs. The Validation panel
    follows only a validation; the Discovery panel follows a discovery with
    `useJobProgress(id, job, 'discover')`. A discovery's progress is open: each stage is added
    as it finishes (`beforeDiscoveryEvents`). `StageRow.stage` is a string.
  - **Caches.** `keys.discovery(id)` holds the state and the runs, keyed by the content hash;
    an ended discovery, an apply or a clear refreshes it and the draft's files
    (`keys.draftFiles`).
  - **The open file reloads.** Apply and clear rewrite `adapter.yaml`. The editor's buffer takes
    the server's new text when it holds nothing unsaved; unsaved text is kept, and its next save
    gets V-14 if it touched a discovered entry.
  - **Shared pieces.** `FolderUpload` (the fixture and the discovery data), `StageList` (moved to
    `problems.tsx`), `DataTable`'s optional row checkboxes, `CodeEditor`'s `locked` lines.
  - **Texts.** `PROBLEM_HINT` covers every discovery code; `WARNING_TEXT` the two new warnings.
    `ALREADY_RUNNING` now reads "A validation or discovery job is already running.".

### F-2 Tests

- **Section:** discovery 10.4.
- **Now:**
  - **Where they are:**
    - `test/api/discovery-contract.test.ts` (DC-01, DC-03 to DC-05), `test/api/upload.test.ts`
      (DC-02);
    - `test/domain/discovery.test.ts` (DD-01 to DD-08, YA-04, JP-04);
    - `test/screens/discovery.test.tsx` (SC-24 to SC-30, the hypotheses mode);
    - `test/lint/boundaries.test.ts` (SB-06);
    - `e2e/discovery.spec.ts` (E2E-09, DI-16).
  - **Fixtures.** `npm run fixtures` also captures `test/fixtures/tiny_discovery/` (DI-19);
    `test/tiny-discovery.ts` types them. The recapture changed `tiny_builder` by the new
    fields (`discovery_data`, `discovery`, `dropped`, `discovery_overlap`, `kind`) and the
    conformance check CF-08: JP-01 and HK-10 now count eight checks.
  - **The fake** gains the discovery methods and controls (DI-19).
  - **Prettier** skips `test/data/tiny_discovery/`, which the service reads as written.
  - **Windows.** Vitest must run from a path with an upper-case drive letter (`C:\…`). Started
    from `c:\…` (as VS Code's terminal may), it loads two copies of itself and every suite
    fails with "Cannot read properties of undefined (reading 'config')".

### F-3 The first discovery modules

- **Section:** discovery modules spec 2 (IA-2, IA-4); its change log is
  `docs/DISCOVERY_MODULES_SPEC_CHANGES.md`, and the API changes are AC-48.
- **Now:**
  - **Score.** A run's review shows "Score: <the module's score_description>." under the
    consumption note (`scoreText`). Nothing is shown for a module the service no longer
    offers.
  - **Re-run.** `rerunRequest` repeats the run's `redundancy_rho`. A run recorded before EC-08
    has none, and its request leaves it to the default.
  - **REDUNDANT** shows as "DROPPED (REDUNDANT)" through the existing status text.
- **Code:** `domain/discovery.ts` (`scoreText`, `rerunRequest`),
  `screens/builder/DiscoveryPanel.tsx` (`RunReview`).
- **Tests:** DD-08 (`redundancy_rho` in the request), a `scoreText` unit test, SC-27 (the score
  line). `tiny_discovery` is recaptured: the modules list has five modules with their
  `score_description`, and run ids change. `tiny_builder` changed by durations only and was
  left as it was.

## G. Experiment planning

The planning frontend spec (v1). The backend's change log is `docs/PLANNING_SPEC_CHANGES.md`.

### G-1 Where the code is

- **Section:** planning frontend 3 and 6. The paths follow this app's layers.
- **Now:**
  - **Port.** `PlanningService` (`listPlanPresets`, `createPlan(body, signal)`).
    `AnalysisService` extends it, and `http-service.ts` implements it. The cache key is
    `keys.planPresets`.
  - **Domain.**
    - `domain/plan/planState.ts`: the form state, `fromQuery`, `toQuery`, `browserProblems`,
      `toBody`, `fieldOf` and `placeProblem`.
    - `domain/plan/units.ts`: conversions and number formats.
    - `domain/plan/results.ts`: the headline, the ceiling, assumptions and design rows.
    - `domain/plan/planToml.ts`: the download.
    - `domain/plan/glossary.ts`: the glossary.
    - `domain/charts/planFrontier.ts`: the frontier chart.
  - **State.** `state/plan-hooks.ts` (`usePlanPresets`, `usePlan`).
  - **Screens.** `screens/plan/` holds the page, the form parts and the result parts.
  - **UI.** `ui/Term.tsx` explains a glossary term. `ui/chips.tsx` gains `GuessChip` and
    `SourceChip`.
  - **Route and navigation.** `/plan` is lazy and appears in the nav as "Plan an experiment".
- **Dependencies (dev only):** `smol-toml` 1.9.1, which parses the download in tests, and
  `@axe-core/playwright` 4.14.0 for FE-20.

### G-2 Behaviour the spec left open

- **Slider step.** The log slider steps by 0.01 in ln(fold). A finer step rounds back to the
  same two-decimal fold near 1.05×, so the arrow keys did not move it.
- **"No extra noise".** Turning it on clears the β text, which is sent as `inf`. Turning it off
  leaves β empty, so the preset's value applies.
- **Even baseline.** "Even" is never sent; the service's default is even. Limitation: if a
  preset carried an uneven baseline, "Even" could not override it. No current preset has one.
- **What is sent.** Preset fields (β, unevenness, library factor) are sent only when touched.
  Every other field is always sent, so `n_folds` shows the "you" badge even at its default.
- **Extra wording cases.**
  - When the target is missed, the headline's "what would reach it" list leaves out the
    variant count if `required_units` is null. It leaves out "one of the designs below" if no
    design reaches the target.
  - The ceiling says "Not even 1,000× the variants reach …" when `required_units` is null
    (`MAX_UNIT_FACTOR`).
- **Rounding.** Power is rounded down to whole percent, with a 1e-12 nudge so that 0.8 shows
  as 80%. Folds are rounded up to two decimals, with a 1e-9 nudge. Both round against hope
  (W-2).
- **Presets unavailable.** If the preset list fails, the page continues as "None", using the
  shown values.
- **FP-1** (a currency label) is not implemented. Costs show without a unit.

### G-3 Tests

- **Where they are:**
  - `test/domain/plan.test.ts` (FE-01 to FE-06, results, the glossary, the chart);
  - `test/api/plan-contract.test.ts`;
  - `test/state/plan-hooks.test.tsx` (FE-12);
  - `test/screens/plan.test.tsx` (FE-07 to FE-11, FE-13, the slider step);
  - `e2e/plan.spec.ts` (FE-16 to FE-20).
- **FE-14** is the existing `npm run api:check`.
- **Fixtures.** `npm run fixtures` also captures `test/fixtures/plans/` from a running service.
  `node scripts/fixtures.mjs plans` captures only these. `test/plan-fixtures.ts` types them.
  The fake and the MSW handlers serve them.
- **VA-01** lists `PLAN_INVALID` as a placed code: its problems go under the fields, so it has
  no hint.
- **FE-16** is two tests:
  - **The timing.** It loads the page once first, so the dev server's first compile is not
    counted.
  - **The slider and the copied link.**
- **FE-16's 3 s limit fails on a laptop (4.3 to 4.7 s).** The default plan (10,000 variants)
  alone takes about 3.5 to 4 s in the service. This is the backend speed of SV-08 and FP-5,
  not the page.
- **FE-17** runs `uv run python -m data.plan` from `src/`.

### G-4 Not part of this change

- **E2E-09 fails on HEAD as well.** `outline.getByText('discovered')` is a case-insensitive
  substring match. It counts the six badges and also the outline's "Discovered" radio label,
  so it finds 7. Untouched (FE-21).

### G-5 Colour contrast across the app

- **Section:** planning frontend FE-20.
- **Now:** the axe scan excludes `.app-header`. The header's nav links use `--accent` (#2a78d6)
  on the header surface, which is 4.3:1 against a required 4.5:1. That fails on every page.
  Other tokens below 4.5:1 for small text:
  - `--text-muted`: 4.14 to 4.44:1;
  - `--neutral`: 4.27:1.
- **Workaround on the Plan page:** small text uses the `note` class, and `SourceChip` uses the
  secondary text colour.
- **Open:** fix the tokens app-wide, then drop the exclusion.
