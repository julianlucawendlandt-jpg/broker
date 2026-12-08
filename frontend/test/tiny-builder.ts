// The adapter builder responses captured by `npm run fixtures` on the stored MPRA test adapter
// (builder spec 4.4), typed by the contract. Treat them as read-only; `copy` before changing.
import type {
  AdapterInfo,
  DraftInfo,
  FeaturePreview,
  FeatureSpecInfo,
  JobEvent,
  Problem,
  ValidationReport,
} from '../src/api/service';
import adapters from './fixtures/tiny_builder/adapters.json';
import draftFailed from './fixtures/tiny_builder/draft_failed.json';
import draftFiles from './fixtures/tiny_builder/draft_files.json';
import draftImported from './fixtures/tiny_builder/draft_imported.json';
import draftNew from './fixtures/tiny_builder/draft_new.json';
import draftNewFiles from './fixtures/tiny_builder/draft_new_files.json';
import draftValidated from './fixtures/tiny_builder/draft_validated.json';
import featureSpec from './fixtures/tiny_builder/feature_spec.json';
import jobFailed from './fixtures/tiny_builder/job_failed.json';
import jobPassed from './fixtures/tiny_builder/job_passed.json';
import previewFeature from './fixtures/tiny_builder/preview_feature.json';
import adapterExists from './fixtures/tiny_builder/problem_adapter_exists.json';
import problemPreview from './fixtures/tiny_builder/problem_preview.json';
import validationNone from './fixtures/tiny_builder/problem_validation_none.json';
import published from './fixtures/tiny_builder/published.json';
import reportFailed from './fixtures/tiny_builder/report_failed.json';
import reportPassed from './fixtures/tiny_builder/report_passed.json';
import { copy } from './tiny-ribo';

function as<T>(json: unknown): T {
  return json as T;
}

/** The texts of a draft's editable files, by path. */
export type DraftTexts = Record<string, string>;

export const builder = {
  /** A blank draft "tiny_assay 0.1.0" (the template: adapter.yaml only, no fixture). */
  draftNew: as<DraftInfo>(draftNew),
  draftNewFiles: as<DraftTexts>(draftNewFiles),
  /** The stored MPRA test adapter imported from its zip: valid, not yet validated. */
  draft: as<DraftInfo>(draftImported),
  files: as<DraftTexts>(draftFiles),
  /** The same draft after its passing validation (job_000000000001). */
  draftValidated: as<DraftInfo>(draftValidated),
  jobPassed: as<JobEvent[]>(jobPassed),
  reportPassed: as<ValidationReport>(reportPassed),
  /** Version 1.0.1 whose uaug hook fails at run time: build FAILED, STARLARK_RUNTIME. */
  draftFailed: as<DraftInfo>(draftFailed),
  jobFailed: as<JobEvent[]>(jobFailed),
  reportFailed: as<ValidationReport>(reportFailed),
  preview: as<FeaturePreview>(previewFeature),
  /** The draft published: the stored adapter mpra_polysome_stored 1.0.0. */
  published: as<AdapterInfo>(published),
  /** GET /adapters with it: the two built-ins and the stored adapter. */
  adapters: as<AdapterInfo[]>(adapters),
  /** Its default features: the feature spec embedded in its v1 adapter.yaml. */
  featureSpec: as<FeatureSpecInfo>(featureSpec),
  problemPreview: as<Problem>(problemPreview),
  problemAdapterExists: as<Problem>(adapterExists),
  problemValidationNone: as<Problem>(validationNone),
} as const;

/** A crashed job: the first stages of the passing log, then job.error and job.status FAILED. */
export function crashedLog(code: 'LIMIT_EXCEEDED' | 'WORKER_FAILED'): JobEvent[] {
  const error: Problem = {
    type: 'about:blank',
    title: code === 'LIMIT_EXCEEDED' ? 'Limit exceeded' : 'Worker failed',
    status: 422,
    code,
    detail: 'the worker used more than 60 s of CPU',
    problems: [],
    location: null,
  };
  return [
    ...copy(builder.jobPassed.slice(0, 3)), // RUNNING, spec OK, logic OK
    { id: 4, type: 'job.error', data: error },
    { id: 5, type: 'job.status', data: { status: 'FAILED' } },
  ];
}
