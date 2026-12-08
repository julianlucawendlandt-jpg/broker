// npm run fixtures: capture the TinyRibo responses of a running service into
// test/fixtures/tiny_ribo (spec section 9), the adapter builder's responses on the stored MPRA
// test adapter into test/fixtures/tiny_builder (builder spec 4.4), and feature discovery's on
// a dataset of the demo adapter of test/data/tiny_discovery into test/fixtures/tiny_discovery
// (docs/DISCOVERY_SPEC_CHANGES.md, DS-24 in docs/DATA_SPEC_CHANGES.md). Start the service first, from the repository root, with an
// empty adapter home, an empty data root, a database (docs/STORAGE.md) and the discovery test
// doubles:
//
//   python -m service --executor inline --discovery-test-modules --data-root <empty folder> //       --database-url <PostgreSQL URL>
//
// (test/data/tiny_discovery is written by `python test/discovery_draft.py
// frontend/test/data/tiny_discovery`.)
//
// The Plan page's responses go to test/fixtures/plans (planning frontend spec FE-15); rerun
// whenever openapi.json changes. `node scripts/fixtures.mjs plans` captures only those.
//
// Responses are saved as the API sent them, except for three normalisations that keep the
// files free of machine details and stable across captures: the local folder of the inputs
// becomes /data, ids become ds_000000000001 / run_000000000001 / draft_000000000001 /
// job_000000000001 / snap_000000000001, and timestamps become 2026-01-01T00:00:0N.000000Z in order of first
// appearance.
import { mkdir, readdir, readFile, rm, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const BASE = process.env.API_BASE_URL ?? 'http://127.0.0.1:8765/api/v1';
const DATA = path.join(ROOT, 'test', 'data');
const OUT = path.join(ROOT, 'test', 'fixtures', 'tiny_ribo');
const BUILDER_OUT = path.join(ROOT, 'test', 'fixtures', 'tiny_builder');
const DISCOVERY_OUT = path.join(ROOT, 'test', 'fixtures', 'tiny_discovery');
const PLANS_OUT = path.join(ROOT, 'test', 'fixtures', 'plans');
const DEMO = path.join(DATA, 'tiny_discovery');
const ADAPTER_ZIP = path.join(DATA, 'mpra_polysome_stored-1.0.0.zip');
const STORED = 'mpra_polysome_stored';
const TIMESTAMP = /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d\d:\d\d)$/;

const ids = new Map();
const times = new Map();

// A path below DATA, written with either separator, up to the next blank or quote.
const LOCAL_PATH = new RegExp(
  `(${[DATA, DATA.replaceAll('\\', '/')].map((p) => p.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})([^\\s'"]*)`,
  'g',
);

function normaliseText(s) {
  let out = s.replace(LOCAL_PATH, (_match, _root, rest) => `/data${rest.replaceAll('\\', '/')}`);
  for (const [real, fixed] of ids) out = out.split(real).join(fixed);
  if (TIMESTAMP.test(out)) {
    if (!times.has(out))
      times.set(out, `2026-01-01T00:00:${String(times.size).padStart(2, '0')}.000000Z`);
    out = times.get(out);
  }
  return out;
}

function normalise(value) {
  if (typeof value === 'string') return normaliseText(value);
  if (Array.isArray(value)) return value.map(normalise);
  if (value !== null && typeof value === 'object') {
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, normalise(v)]));
  }
  return value;
}

function rememberId(real, prefix) {
  if (ids.has(real)) return;
  const n = [...ids.values()].filter((fixed) => fixed.startsWith(prefix)).length + 1;
  ids.set(real, `${prefix}${String(n).padStart(12, '0')}`);
}

async function call(method, route, body, expected) {
  const response = await fetch(`${BASE}${route}`, {
    method,
    headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await response.text();
  if (response.status !== expected) {
    throw new Error(`${method} ${route}: expected ${expected}, got ${response.status}: ${text}`);
  }
  return text === '' ? null : JSON.parse(text);
}

/** POST (or PUT) a multipart form; the parsed answer, which must have the `expected` status. */
async function upload(route, form, expected, method = 'POST') {
  const response = await fetch(`${BASE}${route}`, { method, body: form });
  const text = await response.text();
  if (response.status !== expected) {
    throw new Error(`${method} ${route}: expected ${expected}, got ${response.status}: ${text}`);
  }
  return JSON.parse(text);
}

/** A PENDING snapshot holding the files of a folder (no subfolders), one PUT per file. */
async function snapshotOf(dir) {
  const snapshot = await call('POST', '/snapshots', undefined, 201);
  rememberId(snapshot.id, 'snap_');
  for (const name of (await readdir(dir)).sort()) {
    const route = `/snapshots/${snapshot.id}/files/${encodeURIComponent(name)}`;
    const response = await fetch(`${BASE}${route}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/octet-stream' },
      body: await readFile(path.join(dir, name)),
    });
    if (response.status !== 200) {
      throw new Error(
        `PUT ${route}: expected 200, got ${response.status}: ${await response.text()}`,
      );
    }
  }
  return snapshot.id;
}

/** The files of a folder (no subfolders) as the multipart form of a folder upload. */
async function folderForm(dir) {
  const form = new FormData();
  for (const name of (await readdir(dir)).sort()) {
    form.append('files', new Blob([await readFile(path.join(dir, name))]), name);
  }
  return form;
}

async function save(name, value, out = OUT) {
  const file = path.join(out, `${name}.json`);
  await mkdir(path.dirname(file), { recursive: true });
  await writeFile(file, `${JSON.stringify(normalise(value), null, 2)}\n`, 'utf8');
}

function parseEvents(text) {
  const events = [];
  for (const block of text.split('\n\n')) {
    const fields = Object.fromEntries(
      block
        .split('\n')
        .filter((line) => line !== '' && !line.startsWith(':'))
        .map((line) => [
          line.slice(0, line.indexOf(':')),
          line.slice(line.indexOf(':') + 1).trim(),
        ]),
    );
    if (fields.event)
      events.push({ id: Number(fields.id), type: fields.event, data: JSON.parse(fields.data) });
  }
  return events;
}

/** The files of a draft as {path: text}, but the fixture and what discovery owns. */
async function draftTexts(draft) {
  const texts = {};
  for (const { path: rel } of draft.files) {
    if (/^(fixture|learned|discovery_data)\//.test(rel)) continue;
    const route = `/adapter-drafts/${draft.id}/files/${encodeURIComponent(rel)}`;
    texts[rel] = (await call('GET', route, undefined, 200)).text;
  }
  return texts;
}

/** Validate a draft; the job's events once it ended, the report and the draft after it. */
async function validated(draftId) {
  const route = `/adapter-drafts/${draftId}`;
  const { job_id: job } = await call('POST', `${route}/validate`, undefined, 202);
  rememberId(job, 'job_');
  const events = parseEvents(await (await fetch(`${BASE}/jobs/${job}/events`)).text());
  const report = await call('GET', `${route}/validation`, undefined, 200);
  const draft = await call('GET', route, undefined, 200);
  return { events, report, draft };
}

/** The adapter builder's responses on the stored MPRA test adapter (builder spec 4.4). */
async function builder() {
  const keep = (name, value) => save(name, value, BUILDER_OUT);
  const drafts = '/adapter-drafts';
  const blank = await call('POST', drafts, { name: 'tiny_assay', version: '0.1.0' }, 201);
  rememberId(blank.id, 'draft_');
  await keep('draft_new', blank);
  await keep('draft_new_files', await draftTexts(blank));
  await keep(
    'problem_validation_none',
    await call('GET', `${drafts}/${blank.id}/validation`, undefined, 409),
  );

  const zip = new FormData();
  zip.append('file', new Blob([await readFile(ADAPTER_ZIP)]), path.basename(ADAPTER_ZIP));
  const imported = await upload('/adapters/import', zip, 201);
  rememberId(imported.id, 'draft_');
  await keep('draft_imported', imported);
  const texts = await draftTexts(imported);
  await keep('draft_files', texts);

  const passed = await validated(imported.id);
  await keep('job_passed', passed.events);
  await keep('report_passed', passed.report);
  await keep('draft_validated', passed.draft);
  const preview = `${drafts}/${imported.id}/preview`;
  const feature = { feature: 'uaug_oof', n_units: 20 };
  await keep('preview_feature', await call('POST', preview, feature, 200));
  const unknown = { feature: 'nope', n_units: 5 };
  await keep('problem_preview', await call('POST', preview, unknown, 422));

  await keep('published', await call('POST', `${drafts}/${imported.id}/publish`, undefined, 201));
  await keep('adapters', await call('GET', '/adapters', undefined, 200));
  const embedded = encodeURIComponent(`${STORED}.embedded`);
  await keep('feature_spec', await call('GET', `/feature-specs/${embedded}`, undefined, 200));
  const taken = { name: STORED, version: '1.0.0' };
  await keep('problem_adapter_exists', await call('POST', drafts, taken, 409));

  // A new version whose uaug hook fails at run time: the build stage fails (STARLARK_RUNTIME).
  const next = await call('POST', drafts, { name: STORED, version: '1.0.1', base: taken }, 201);
  rememberId(next.id, 'draft_');
  const star = 'logic/features.star';
  const broken = texts[star].replace('["uaug"]\n', '["no_such_key"]\n');
  if (broken === texts[star]) throw new Error(`${star} has no uaug hook to break`);
  const route = `${drafts}/${next.id}/files/${encodeURIComponent(star)}`;
  await call('PUT', route, { text: broken }, 200);
  const failed = await validated(next.id);
  await keep('job_failed', failed.events);
  await keep('report_failed', failed.report);
  await keep('draft_failed', failed.draft);

  for (const { id } of await call('GET', drafts, undefined, 200)) {
    await call('DELETE', `${drafts}/${id}`, undefined, 204);
  }
  await call('DELETE', `/adapters/${STORED}/1.0.0`, undefined, 204);
}

/**
 * Feature discovery on a dataset of the demo adapter (DS-24): its modules, a review run of
 * test_fixed, its job, the dataset's runs and the review, and a learned set of all STRONG.
 */
async function discovery() {
  const keep = (name, value) => save(name, value, DISCOVERY_OUT);
  await keep('modules', await call('GET', '/discovery/modules', undefined, 200));
  const draft = await call('POST', '/adapter-drafts', { name: 'disc_demo', version: '1.0.0' }, 201);
  rememberId(draft.id, 'draft_');
  const route = `/adapter-drafts/${draft.id}`;
  const spec = await readFile(path.join(DEMO, 'adapter.yaml'), 'utf8');
  await call('PUT', `${route}/files/adapter.yaml`, { text: spec }, 200);
  await upload(`${route}/fixture`, await folderForm(path.join(DEMO, 'fixture')), 200);
  if (!(await validated(draft.id)).report.ok) throw new Error('the demo adapter is not valid');
  await call('POST', `${route}/publish`, undefined, 201);
  await call('DELETE', route, undefined, 204);

  const snapshot = await snapshotOf(path.join(DEMO, 'data'));
  await call('POST', `/snapshots/${snapshot}/commit`, undefined, 200);
  const dataset = await call('POST', '/datasets', { snapshot_id: snapshot }, 201);
  rememberId(dataset.id, 'ds_');
  await keep('dataset', dataset);

  // The fewest units a run allows: the last step's strength subsamples hold 1000 of 1700.
  const scheme = {
    type: 'adaptive',
    seed: 7,
    cap: 0.8,
    schedule: [0.8],
    strength: { b: 5, subsample: 0.8 },
  };
  const request = { dataset: dataset.id, module: 'test_fixed', scheme };
  const job = await call('POST', '/discovery/runs', request, 202);
  rememberId(job.job_id, 'job_');
  await keep('job_ref', job);
  const events = parseEvents(await (await fetch(`${BASE}/jobs/${job.job_id}/events`)).text());
  await keep('job_review', events);
  await keep('job_done', await call('GET', `/jobs/${job.job_id}`, undefined, 200));
  const runId = events.find((e) => e.data.stage === 'run_id').data.run_id;
  const runs = `/discovery/runs?dataset=${encodeURIComponent(dataset.id)}`;
  await keep('runs', await call('GET', runs, undefined, 200));
  await keep('run_detail', await call('GET', `/discovery/runs/${runId}`, undefined, 200));
  await keep('problem_run_not_found', await call('GET', '/discovery/runs/nope', undefined, 404));

  const selection = { selection: { kind: 'all_strong' }, name_prefix: 'disc_' };
  const learnedSet = `/discovery/runs/${runId}/learned-sets`;
  await keep('learned_set', await call('POST', learnedSet, selection, 201));

  await call('DELETE', `/datasets/${dataset.id}`, undefined, 204);
  await call('DELETE', `/snapshots/${snapshot}`, undefined, 204);
  await call('DELETE', '/adapters/disc_demo/1.0.0', undefined, 204);
}

/**
 * The Plan page's request bodies, each the body the page sends for its URL query (a domain test
 * checks `toBody(fromQuery(query))` against it), and the default plan the page opens with.
 */
const PLAN_DEFAULT = {
  plan: { id: 'web', preset: 'placeholder' },
  scenario: {
    n_units: 10000,
    n_bins: 4,
    n_replicates: 3,
    reads_per_library: 20000000,
    prevalence: 0.05,
    n_folds: 5,
    seed: 0,
  },
  question: { effect: Math.log(1.5), power_target: 0.8, alpha: 0.05 },
  design_space: { replicates: [2, 3, 4], depth_multipliers: [0.5, 1, 2, 4] },
  prices: { per_library: 0, per_million_reads: 0 },
};
const planBody = (scenario = {}, prices = {}) => ({
  ...PLAN_DEFAULT,
  scenario: { ...PLAN_DEFAULT.scenario, ...scenario },
  prices: { ...PLAN_DEFAULT.prices, ...prices },
});
/** name -> [query, body]: one plan for each case of the page's headline and notices. */
const PLANS = {
  defaults: ['', planBody()], // reaches the target
  short: [
    'v=1&units=1000&reads=10k&lib=300&mreads=4',
    planBody(
      { n_units: 1000, reads_per_library: 10000 },
      { per_library: 300, per_million_reads: 4 },
    ),
  ], // short of the target; more reads help; priced
  ceiling: ['v=1&units=2000&beta=5', planBody({ n_units: 2000, beta: 5 })], // FE-18
  ceiling_guess: ['v=1&units=500&reads=10k', planBody({ n_units: 500, reads_per_library: 10000 })], // the ceiling with the placeholder preset's beta
  unreachable: [
    'v=1&units=40&reads=10k&beta=2',
    planBody({ n_units: 40, reads_per_library: 10000, beta: 2 }),
  ], // no effect up to the MDE search's largest reaches the target
  no_noise: ['v=1&beta=inf', planBody({ beta: 'Infinity' })],
};
const PLAN_INVALID = ['v=1&units=100&prev=0.1', planBody({ n_units: 100, prevalence: 0.001 })];

/** The Plan page's responses (planning frontend spec FE-15): the presets and every plan. */
async function plans() {
  await rm(PLANS_OUT, { recursive: true, force: true });
  const keep = (name, value) => save(name, value, PLANS_OUT);
  await keep('presets', await call('GET', '/plan-presets', undefined, 200));
  for (const [name, [query, body]] of Object.entries(PLANS)) {
    await keep(name, { query, body, response: await call('POST', '/plans', body, 200) });
  }
  const [query, body] = PLAN_INVALID;
  await keep('problem_invalid', { query, body, problem: await call('POST', '/plans', body, 422) });
}

async function main() {
  if (process.argv[2] === 'plans') {
    await plans();
    console.log(`fixtures written to ${path.relative(process.cwd(), PLANS_OUT)}`);
    return;
  }
  await rm(OUT, { recursive: true, force: true });
  await rm(BUILDER_OUT, { recursive: true, force: true });
  await rm(DISCOVERY_OUT, { recursive: true, force: true });
  await save('health', await call('GET', '/health', undefined, 200));
  await save('adapters', await call('GET', '/adapters', undefined, 200));
  // The built-in adapters' default features (DS-24: the catalog lives in a feature spec).
  await save('feature_specs', await call('GET', '/feature-specs', undefined, 200));

  const snapshot = await snapshotOf(path.join(DATA, 'tiny_ribo'));
  await call('POST', `/snapshots/${snapshot}/commit`, undefined, 200);
  const dataset = await call('POST', '/datasets', { snapshot_id: snapshot }, 201);
  rememberId(dataset.id, 'ds_');
  await save('dataset', dataset);
  const rna = await snapshotOf(path.join(DATA, 'tiny_ribo_rna'));
  await save(
    'problem_manifest_invalid',
    await call('POST', `/snapshots/${rna}/commit`, undefined, 422),
  );

  const preview = `/datasets/${dataset.id}/preview`;
  await save('preview', await call('POST', preview, {}, 200));
  await save('preview_AUG', await call('POST', preview, { hypotheses: ['AUG'] }, 200));

  const created = await call('POST', '/runs', { dataset: dataset.id }, 202);
  rememberId(created.id, 'run_');
  await save('run_created', created);
  let run = created;
  while (!['SUCCEEDED', 'FAILED', 'CANCELLED'].includes(run.status)) {
    await new Promise((resolve) => setTimeout(resolve, 100));
    run = await call('GET', `/runs/${created.id}`, undefined, 200);
  }
  if (run.status !== 'SUCCEEDED') throw new Error(`the run ended ${run.status}`);
  const events = await (await fetch(`${BASE}/runs/${created.id}/events`)).text();
  await save('events', parseEvents(events));
  await save('run_finished', run);
  await save('verdicts', await call('GET', `/runs/${run.id}/verdicts`, undefined, 200));
  const tables = await call('GET', `/runs/${run.id}/tables`, undefined, 200);
  await save('tables', tables);
  for (const { name } of tables) {
    await save(
      `tables/${name}`,
      await call('GET', `/runs/${run.id}/tables/${name}?limit=5000`, undefined, 200),
    );
  }
  await save('record', await call('GET', `/runs/${run.id}/record`, undefined, 200));
  await save('dataset_with_run', await call('GET', `/datasets/${dataset.id}`, undefined, 200));

  await call('DELETE', `/datasets/${dataset.id}`, undefined, 204);
  for (const id of [snapshot, rna]) await call('DELETE', `/snapshots/${id}`, undefined, 204);
  await builder();
  await discovery();
  await plans();
  for (const out of [OUT, BUILDER_OUT, DISCOVERY_OUT, PLANS_OUT]) {
    console.log(`fixtures written to ${path.relative(process.cwd(), out)}`);
  }
}

await main();
