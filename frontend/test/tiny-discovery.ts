// Feature discovery's responses captured by `npm run fixtures` on a dataset of the demo adapter
// of test/data/tiny_discovery (docs/DISCOVERY_SPEC_CHANGES.md; DS-24 in
// docs/DATA_SPEC_CHANGES.md: discovery runs on datasets), typed by the contract. Treat them as
// read-only; `copy` before changing.
import type {
  Dataset,
  DiscoveryModuleInfo,
  Job,
  JobEvent,
  JobRef,
  LearnedSetInfo,
  Problem,
  RunDetail,
  RunSummary,
} from '../src/api/service';
import dataset from './fixtures/tiny_discovery/dataset.json';
import jobDone from './fixtures/tiny_discovery/job_done.json';
import jobRef from './fixtures/tiny_discovery/job_ref.json';
import jobReview from './fixtures/tiny_discovery/job_review.json';
import learnedSet from './fixtures/tiny_discovery/learned_set.json';
import modules from './fixtures/tiny_discovery/modules.json';
import runNotFound from './fixtures/tiny_discovery/problem_run_not_found.json';
import runDetail from './fixtures/tiny_discovery/run_detail.json';
import runs from './fixtures/tiny_discovery/runs.json';

/** A v1 adapter.yaml as discovery on drafts wrote it: one discovered feature and its entry. */
const legacyApplied = `spec_version: 1
name: disc_demo
version: 1.0.0

features:
  - name: fraction
    role: covariate
    source: {position_index: {}}
    encode: {categorical: {}}
    doc: The fraction.
  - name: disc_kmer_atgat
    role: hypothesis
    source:
      learned: {file: learned/disc_kmer_atgat.json}
    encode: {binary: {}}
    doc: k-mer ATGAT
    origin:
      run: r_1
      key: kmer:ATGAT
      status: STRONG

catalog:
  - name: KOZAK
    components: [fraction]
    description: hand-written
  - name: DISC_KMER_ATGAT
    components: [disc_kmer_atgat]
    description: k-mer ATGAT
    origin: {run: r_1, key: kmer:ATGAT}
`;

function as<T>(json: unknown): T {
  return json as T;
}

export const discovery = {
  /** GET /discovery/modules with the test doubles (test_fixed, test_random_kmer, ...). */
  modules: as<DiscoveryModuleInfo[]>(modules),
  /** The demo dataset (1700 leaders of disc_demo 1.0.0), registered. */
  dataset: as<Dataset>(dataset),
  jobRef: as<JobRef>(jobRef),
  /** A review run of test_fixed: check, build_data, run_id, step_0, write. */
  jobReview: as<JobEvent[]>(jobReview),
  /** GET /jobs/{id} once it ended: its result names the run. */
  jobDone: as<Job>(jobDone),
  /** GET /discovery/runs?dataset=: the one run. */
  runs: as<RunSummary[]>(runs),
  /** Its review: three STRONG candidates, 80% of the units in one step (CAP). */
  runDetail: as<RunDetail>(runDetail),
  problemRunNotFound: as<Problem>(runNotFound),
  /** All STRONG made into a learned set (prefix disc_). */
  learnedSet: as<LearnedSetInfo>(learnedSet),
  /** A v1 adapter.yaml with one discovered feature and catalog entry (before DS-24). */
  legacyApplied,
} as const;
