// How a validation report reads (builder spec 5.5): a sentence per warning, a hint per builder
// problem code, and the report's parts as rows.
import type { DatasetSummary, ProblemCode, ValidationReport, WarningCode } from '../api/service';
import type { TableRecord } from './tables';

const WARNING_TEXT: Record<WarningCode, string> = {
  FEATURE_CONSTANT_WITHIN_UNITS:
    'The feature is the same at every position of every unit, so it cancels in the model.',
  FEATURE_EQUALS_BASELINE:
    'The hypothesis adds no column pattern beyond the baseline covariates, so it cannot be told apart from them.',
  LOW_SUPPORT:
    'Almost no unit, or almost every unit, carries this flag, so its effect will be hard to recover.',
  SINGLETON_GROUPS:
    'Some cross-validation groups hold a single unit, which weakens the held-out checks.',
  LARGE_DESIGN:
    'The design of this hypothesis is very large; a run will need much memory and time.',
  FIXTURE_TOO_SMALL:
    'The fixture does not exercise every rule of the adapter, so the checks cover less of it.',
  ADAPTER_VERSION_NOT_PINNED:
    'The manifest names the adapter without a version, so the newest published version is used.',
  LEARNED_FEATURE_SPARSE:
    'More than half of the units have no value for this discovered feature, so it is judged on few units.',
  FIXTURE_ALL_DROPPED:
    'No fixture unit has a value for this discovered feature, so its preview is empty.',
};

const LIMIT_HINT = 'The adapter used more time or memory than allowed; reduce the work per unit.';

const PROBLEM_HINT: Partial<Record<ProblemCode, string>> = {
  SPEC_INVALID: 'Correct adapter.yaml where each line points; it names the field and the rule.',
  STARLARK_SYNTAX: 'Fix the Starlark syntax at the line shown.',
  STARLARK_LOAD_FORBIDDEN:
    'Starlark files cannot load other files; put shared code in the same file.',
  STARLARK_RUNTIME: 'A function failed on a fixture unit; the message names the function and unit.',
  STARLARK_TYPE: 'A function returned a value its feature cannot encode; return the expected type.',
  STARLARK_CONTRACT:
    'A function does not take or return what adapter.yaml declares; compare the two.',
  LIMIT_EXCEEDED: LIMIT_HINT,
  WORKER_FAILED: LIMIT_HINT,
  ADAPTER_EXISTS: 'This name and version is already published; choose the next version.',
  DRAFT_NOT_VALIDATED: 'Validate the current content; publishing needs a passing validation of it.',
  DEFINITION_MODIFIED:
    'The stored files were changed on disk after publishing; restore them or publish a new version.',
  // feature discovery (docs/DISCOVERY_SPEC_CHANGES.md)
  DISCOVERY_MODULE_UNKNOWN: 'The service does not offer this discovery module; choose another.',
  PARAMS_INVALID: 'Correct the parameters each line names; the line gives the allowed range.',
  SCHEME_NOT_ALLOWED: 'Choose a scheme the discovery module offers.',
  SCHEME_NOT_CERTIFIED: 'Choose a scheme that is certified for this module version.',
  DISCOVERY_DATA_MISSING: 'Upload discovery data before running discovery.',
  DATA_STAGES_INVALID:
    'Fix the inputs, units and parameters of adapter.yaml first; discovery reads the data through them.',
  JOB_ACTIVE: 'Wait for the running job of this draft to end.',
  RUN_NOT_FOUND: 'The run no longer exists; run discovery again.',
  RUN_STALE: 'The data stages changed since this run; run discovery again.',
  CANDIDATE_UNKNOWN: 'Select candidates of this run that were kept, or include WEAK ones.',
  FEATURE_NAME_CLASH:
    'A hand-written feature or catalog entry has a discovered name; choose another name prefix.',
  YAML_NOT_EDITABLE:
    'Write the features and catalog lists of adapter.yaml in block style, one "- " item per line.',
  FILE_OWNED_BY_DISCOVERY: 'Discovery writes these files; apply or clear a discovery run instead.',
  PAYLOAD_TOO_LARGE: 'The discovery data exceed the size limit of the service; upload fewer units.',
  DISCOVERY_MODULE_CONTRACT_VIOLATION:
    'The discovery module returned output that breaks its contract; report it to its authors.',
  DISCOVERY_MODULE_FAILED: 'The discovery module failed; the message says where.',
  DISCOVERY_BUDGET_EXCEEDED:
    'Discovery ran out of time; allow more seconds per call or use less data.',
};

/** The builder problem codes that have a hint (VA-01 checks them against the contract). */
export const HINTED_CODES = Object.keys(PROBLEM_HINT) as ProblemCode[];

export function warningText(code: WarningCode): string {
  return WARNING_TEXT[code];
}

/** What to do about a builder problem; null for codes that are not the builder's. */
export function problemHint(code: string): string | null {
  return PROBLEM_HINT[code as ProblemCode] ?? null;
}

export interface Fact {
  label: string;
  value: string;
}

/** The summary's facts; with applied discovery, how the fixture overlaps its training units. */
export function summaryFacts(summary: DatasetSummary): Fact[] {
  const facts = [
    { label: 'Units', value: String(summary.n_units) },
    { label: 'Positions', value: String(summary.n_positions) },
    { label: 'Replicates', value: summary.replicates.join(', ') },
    { label: 'Channels', value: summary.channels.join(', ') },
  ];
  const overlap = summary.discovery_overlap;
  if (overlap === null || overlap === undefined) return facts;
  const value = overlap.independent
    ? `no fixture unit was used by discovery run ${overlap.run}`
    : `${overlap.n_overlap} fixture units were used by discovery run ${overlap.run}`;
  return [...facts, { label: 'Discovery overlap', value }];
}

/** The units a learned feature has no value for, by reason ("USED_FOR_DISCOVERY 12"). */
function droppedText(dropped: Record<string, number> | undefined): string {
  return Object.entries(dropped ?? {})
    .filter(([, n]) => n > 0)
    .map(([reason, n]) => `${reason} ${n}`)
    .join(', ');
}

export function featureRecords(summary: DatasetSummary): TableRecord[] {
  return summary.features.map(({ name, role, kind, n_columns, dropped }) => ({
    name,
    role,
    kind,
    n_columns,
    dropped: droppedText(dropped),
  }));
}

/** The conformance checks, sorted CF-01 … CF-08. */
export function checkRecords(report: ValidationReport): TableRecord[] {
  return [...report.conformance]
    .sort((a, b) => a.check.localeCompare(b.check))
    .map(({ check, passed, detail }) => ({ check, passed, detail }));
}
