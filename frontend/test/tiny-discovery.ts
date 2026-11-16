// Feature discovery's responses captured by `npm run fixtures` on the demo draft of
// test/data/tiny_discovery (docs/DISCOVERY_SPEC_CHANGES.md), typed by the contract. Treat them
// as read-only; `copy` before changing.
import type {
  DiscoveryModuleInfo,
  DiscoveryState,
  DraftInfo,
  JobEvent,
  JobRef,
  Problem,
  RunDetail,
  ValidationReport,
} from '../src/api/service';
import draftApplied from './fixtures/tiny_discovery/draft_applied.json';
import draftCleared from './fixtures/tiny_discovery/draft_cleared.json';
import draftData from './fixtures/tiny_discovery/draft_data.json';
import draftStale from './fixtures/tiny_discovery/draft_stale.json';
import filesApplied from './fixtures/tiny_discovery/files_applied.json';
import jobRef from './fixtures/tiny_discovery/job_ref.json';
import jobReview from './fixtures/tiny_discovery/job_review.json';
import modules from './fixtures/tiny_discovery/modules.json';
import runNotFound from './fixtures/tiny_discovery/problem_run_not_found.json';
import reportApplied from './fixtures/tiny_discovery/report_applied.json';
import runDetail from './fixtures/tiny_discovery/run_detail.json';
import stateApplied from './fixtures/tiny_discovery/state_applied.json';
import stateProposed from './fixtures/tiny_discovery/state_proposed.json';
import stateStale from './fixtures/tiny_discovery/state_stale.json';
import spec from './data/tiny_discovery/adapter.yaml?raw';
import type { DraftTexts } from './tiny-builder';

function as<T>(json: unknown): T {
  return json as T;
}

export const discovery = {
  /** The demo draft's adapter.yaml as written, before discovery. */
  spec,
  /** GET /discovery/modules with the test doubles (test_fixed, test_random_kmer, ...). */
  modules: as<DiscoveryModuleInfo[]>(modules),
  /** The demo draft (disc_demo 1.0.0) with its fixture and discovery data, no run. */
  draftData: as<DraftInfo>(draftData),
  jobRef: as<JobRef>(jobRef),
  /** A review run of test_fixed: check, build_data, run_id, step_0, write. */
  jobReview: as<JobEvent[]>(jobReview),
  stateProposed: as<DiscoveryState>(stateProposed),
  /** Its review: three STRONG candidates, 80% of the units in one step (CAP). */
  runDetail: as<RunDetail>(runDetail),
  problemRunNotFound: as<Problem>(runNotFound),
  /** All STRONG applied: adapter.yaml with three discovered features and catalog entries. */
  draftApplied: as<DraftInfo>(draftApplied),
  filesApplied: as<DraftTexts>(filesApplied),
  stateApplied: as<DiscoveryState>(stateApplied),
  reportApplied: as<ValidationReport>(reportApplied),
  /** min_reads' default changed after applying: the applied run is stale. */
  draftStale: as<DraftInfo>(draftStale),
  stateStale: as<DiscoveryState>(stateStale),
  draftCleared: as<DraftInfo>(draftCleared),
} as const;
