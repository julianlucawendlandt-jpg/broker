# Workflow reliability (frontend_workflow)

A frontend for one use case: which case inputs, paths and step values are reliably linked to
the failure of workflow runs. It is built on the same analysis service as `frontend/` and the
same stack (React 19, React Router 7, TanStack Query 5, Vite 7, TypeScript 6). It shows only
datasets of the `workflow_runs` adapter.

```
npm install
npm run dev            # http://localhost:5174, proxies /api to the service on 127.0.0.1:8765
WF_SERVICE=http://127.0.0.1:8766 npm run dev     # another service address
npm test               # domain tests (markers, Holm, permutation counts)
npm run build
npm run api:gen        # regenerate src/api/generated from openapi.json (copy of frontend/)
```

The service itself: `cd src && uv run python -m service` from the repository root.

## Screens

| Route | What it is for |
|---|---|
| `/` | The workflows (datasets of `workflow_runs`) and the state of their latest analysis |
| `/add` | Add a workflow's run folder: upload it, open or delete stored workflow data, or connect an n8n workflow and pull its executions (the service needs `SECRETS_KEY` to store the API key) |
| `/workflows/:id` | The data in workflow terms, step patterns (find them, choose which searches to test), the marker picker, the analysis settings, past analyses |
| `/analyses/:id` | Progress while it runs; then the findings, grouped by outcome |
| `/guide` | How to read the results, every term in plain words and, from “Detailed” on, exactly |

## Step patterns

Step patterns are found on the service (`POST /datasets/{id}/step-discovery`, a job) and kept
as learned sets (DS-24 in `docs/DATA_SPEC_CHANGES.md`). A workflow's page offers the sets found
on it (on this data first, then on earlier pulls of the same workflow); the chosen ones go into
the preview and the analysis as `features.learned_sets`, which adds their patterns as markers
and leaves out the runs of the cases they were found on. By default the sets of the latest
analysis stay chosen.

## Levels of detail

A switch at the top (Plain, Detailed, Statistician) decides how many numbers are on screen.
Every level shows the same outcomes; nothing is re-decided by the app.

- **Plain**: outcomes, one sentence each, the improvement as a bar with its range.
- **Detailed**: the improvement in %, the shuffle-test p, the corrected p, power at the target
  effect, each term explained; exact definitions in tooltips.
- **Statistician**: the core's fields as reported (label, modifiers, `g_rw` and its interval in
  nats per run, `p`, `p_adjusted`, `power`, `beta`, spec id) and the effective spec.

## Statistical exactness

- Outcomes are the core's verdict labels, grouped: `RECOVERABLE` (with `TRANSFER_IMPRECISE`:
  “size uncertain”), `ABSENT_AT_ADEQUATE_POWER` (“ruled out”), `UNDERPOWERED`
  (“inconclusive”), `NON_IDENTIFIABLE`, `NOT_EVALUATED`.
- “Prediction improvement” is `exp(g_rw) − 1`: the geometric-mean factor by which the model
  with the marker raises the probability of the observed outcome of a held-out run.
- The target effect is shown as an odds ratio, `exp(delta_star)`; entering one sends
  `delta_star = ln(odds ratio)`.
- The service does not send the Holm-adjusted p; `src/domain/findings.ts` recomputes it exactly
  as `core/verdict.py holm` (tested against the core's values). The number of shuffles comes
  from the `nulls` table, and the minimum the service will run from the same rule as
  `core/planner.py permutations` (SC-48).
- A pass whose adjusted p equals alpha at the shuffle resolution is flagged: one more matching
  shuffle would have failed it.
- Power is the core's simulated power at the uncorrected alpha; the texts say so.

## Not there yet (needs the service)

- Whether runs with a marker fail more or less often, and the failure rates with and without
  it. The verdicts do not carry a direction; these are counts over the test runs.
- A pattern's score and module: the learned set has them, the app shows only its support (at
  Statistician level).
