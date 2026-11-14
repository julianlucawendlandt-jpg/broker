// npm run fixtures: capture the TinyRibo responses of a running service into
// test/fixtures/tiny_ribo (spec section 9), and the adapter builder's responses on the stored
// MPRA test adapter into test/fixtures/tiny_builder (builder spec 4.4). Start the service
// first, from the repository root, with an empty adapter home:
//
//   python -m service --executor inline
//
// Responses are saved as the API sent them, except for three normalisations that keep the
// files free of machine details and stable across captures: the local folder of the inputs
// becomes /data, ids become ds_000000000001 / run_000000000001 / draft_000000000001 /
// job_000000000001, and timestamps become 2026-01-01T00:00:0N.000000Z in order of first
// appearance.
import { mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const BASE = process.env.API_BASE_URL ?? 'http://127.0.0.1:8765/api/v1';
const DATA = path.join(ROOT, 'test', 'data');
const OUT = path.join(ROOT, 'test', 'fixtures', 'tiny_ribo');
const BUILDER_OUT = path.join(ROOT, 'test', 'fixtures', 'tiny_builder');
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

/** POST a multipart form; the parsed answer, which must have the `expected` status. */
async function upload(route, form, expected) {
  const response = await fetch(`${BASE}${route}`, { method: 'POST', body: form });
  const text = await response.text();
  if (response.status !== expected) {
    throw new Error(`POST ${route}: expected ${expected}, got ${response.status}: ${text}`);
  }
  return JSON.parse(text);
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

/** The editable files of a draft (adapter.yaml, logic/*.star) as {path: text}. */
async function draftTexts(draft) {
  const texts = {};
  for (const { path: rel } of draft.files) {
    if (rel.startsWith('fixture/')) continue;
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

async function main() {
  await rm(OUT, { recursive: true, force: true });
  await rm(BUILDER_OUT, { recursive: true, force: true });
  await save('health', await call('GET', '/health', undefined, 200));
  await save('adapters', await call('GET', '/adapters', undefined, 200));

  const manifest = path.join(DATA, 'tiny_ribo', 'manifest.toml');
  const dataset = await call('POST', '/datasets', { manifest_path: manifest }, 201);
  rememberId(dataset.id, 'ds_');
  await save('dataset', dataset);
  const rna = path.join(DATA, 'tiny_ribo_rna', 'manifest.toml');
  await save(
    'problem_manifest_invalid',
    await call('POST', '/datasets', { manifest_path: rna }, 422),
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
  await builder();
  for (const out of [OUT, BUILDER_OUT]) {
    console.log(`fixtures written to ${path.relative(process.cwd(), out)}`);
  }
}

await main();
