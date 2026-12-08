// The TinyRibo responses captured by `npm run fixtures`, typed by the contract. They are API
// responses, so they are cast to the DTO types once, here. Treat them as read-only.
import type {
  AdapterInfo,
  Dataset,
  FeatureSpecInfo,
  Health,
  Problem,
  Run,
  RunEvent,
  SpecPreview,
  TableInfo,
  TableName,
  TablePage,
  Verdict,
} from '../src/api/service';
import adapters from './fixtures/tiny_ribo/adapters.json';
import dataset from './fixtures/tiny_ribo/dataset.json';
import datasetWithRun from './fixtures/tiny_ribo/dataset_with_run.json';
import events from './fixtures/tiny_ribo/events.json';
import featureSpecs from './fixtures/tiny_ribo/feature_specs.json';
import health from './fixtures/tiny_ribo/health.json';
import preview from './fixtures/tiny_ribo/preview.json';
import previewAUG from './fixtures/tiny_ribo/preview_AUG.json';
import manifestInvalid from './fixtures/tiny_ribo/problem_manifest_invalid.json';
import record from './fixtures/tiny_ribo/record.json';
import runCreated from './fixtures/tiny_ribo/run_created.json';
import runFinished from './fixtures/tiny_ribo/run_finished.json';
import tables from './fixtures/tiny_ribo/tables.json';
import verdicts from './fixtures/tiny_ribo/verdicts.json';

const pageFiles = import.meta.glob<unknown>('./fixtures/tiny_ribo/tables/*.json', {
  eager: true,
  import: 'default',
});

function as<T>(json: unknown): T {
  return json as T;
}

const pages = Object.fromEntries(
  Object.entries(pageFiles).map(([file, page]) => [
    file.replace(/^.*\/(\w+)\.json$/, '$1'),
    as<TablePage>(page),
  ]),
) as Record<TableName, TablePage>;

/** The fixtures, plus the facts of spec section 9 that tests use. */
export const tiny = {
  health: as<Health>(health),
  adapters: as<AdapterInfo[]>(adapters),
  /** GET /feature-specs: the built-in adapters' feature specs (their defaults among them). */
  featureSpecs: as<FeatureSpecInfo[]>(featureSpecs),
  dataset: as<Dataset>(dataset),
  datasetWithRun: as<Dataset>(datasetWithRun),
  preview: as<SpecPreview>(preview),
  previewAUG: as<SpecPreview>(previewAUG),
  runCreated: as<Run>(runCreated),
  runFinished: as<Run>(runFinished),
  events: as<RunEvent[]>(events),
  verdicts: as<Verdict[]>(verdicts),
  tables: as<TableInfo[]>(tables),
  pages,
  record: as<unknown>(record),
  problemManifestInvalid: as<Problem>(manifestInvalid),
  nTasks: 18,
  hypotheses: ['AUG', 'SW'],
} as const;

/** A deep copy of a fixture, for code that may change what it is given. */
export function copy<T>(value: T): T {
  return structuredClone(value);
}

export function ribo(): AdapterInfo {
  const adapter = tiny.adapters.find((a) => a.name === 'ribo');
  if (adapter === undefined) throw new Error('the adapters fixture has no ribo adapter');
  return adapter;
}

/** The first 10 events of the TinyRibo log, then run.error (INTERNAL) and run.status FAILED. */
export function failedLog(): RunEvent[] {
  const error: Problem = {
    type: 'about:blank',
    title: 'Internal error',
    status: 500,
    code: 'INTERNAL',
    detail: 'RuntimeError: planner broke',
    problems: [],
  };
  return [
    ...copy(tiny.events.slice(0, 10)),
    { id: 11, type: 'run.error', data: error },
    { id: 12, type: 'run.status', data: { status: 'FAILED' } },
  ];
}
