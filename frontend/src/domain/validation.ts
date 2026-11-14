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

export function summaryFacts(summary: DatasetSummary): Fact[] {
  return [
    { label: 'Units', value: String(summary.n_units) },
    { label: 'Positions', value: String(summary.n_positions) },
    { label: 'Replicates', value: summary.replicates.join(', ') },
    { label: 'Channels', value: summary.channels.join(', ') },
  ];
}

export function featureRecords(summary: DatasetSummary): TableRecord[] {
  return summary.features.map(({ name, role, kind, n_columns }) => ({
    name,
    role,
    kind,
    n_columns,
  }));
}

/** The conformance checks, sorted CF-01 … CF-07. */
export function checkRecords(report: ValidationReport): TableRecord[] {
  return [...report.conformance]
    .sort((a, b) => a.check.localeCompare(b.check))
    .map(({ check, passed, detail }) => ({ check, passed, detail }));
}
