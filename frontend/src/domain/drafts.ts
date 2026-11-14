// A draft's files and whether it can be published (builder spec 5.1).
import type { DraftInfo, FileInfo, ValidationReport } from '../api/service';

export const SPEC_FILE = 'adapter.yaml';
const LOGIC_DIR = 'logic/';
const FIXTURE_DIR = 'fixture/';
/** The server's rule for the files a draft may edit (data.adapters.build.drafts.EDITABLE). */
const EDITABLE = /^(adapter\.yaml|logic\/[A-Za-z0-9_][A-Za-z0-9_.-]*\.star)$/;
/** The name a new logic file may have in the New file dialog. */
const LOGIC_NAME = /^[a-z_][a-z0-9_]*$/;
export const LOGIC_NAME_RULE = 'Use lower-case letters, digits and _';
/** The server's rule for an adapter's name (data.adapters.utils.spec.NAME). */
const ADAPTER_NAME = /^[a-z][a-z0-9_]{1,40}$/;
export const ADAPTER_NAME_RULE =
  'Use 2 to 41 lower-case letters, digits and _, starting with a letter';
/** Names the UI cannot show: /adapters/new is the New adapter screen. */
const RESERVED_NAMES: ReadonlySet<string> = new Set(['new']);

/** adapter.yaml and logic/<name>.star are edited; everything else (the fixture) is read-only. */
export function isEditable(path: string): boolean {
  return EDITABLE.test(path);
}

export interface FileGroups {
  definition: FileInfo | null;
  logic: FileInfo[]; // by path
  fixture: { count: number; bytes: number };
  other: FileInfo[];
}

export function fileGroups(files: readonly FileInfo[]): FileGroups {
  const fixture = files.filter((f) => f.path.startsWith(FIXTURE_DIR));
  return {
    definition: files.find((f) => f.path === SPEC_FILE) ?? null,
    logic: files
      .filter((f) => f.path.startsWith(LOGIC_DIR) && isEditable(f.path))
      .sort((a, b) => a.path.localeCompare(b.path)),
    fixture: { count: fixture.length, bytes: fixture.reduce((n, f) => n + f.size, 0) },
    other: files.filter((f) => !isEditable(f.path) && !f.path.startsWith(FIXTURE_DIR)),
  };
}

/** The path of a new logic file called `name`, or why the name is refused (the server decides). */
export function logicPath(name: string): string | { error: string } {
  return LOGIC_NAME.test(name) ? `${LOGIC_DIR}${name}.star` : { error: LOGIC_NAME_RULE };
}

/** Why `name` cannot name an adapter, or null when it can. */
export function adapterNameError(name: string): string | null {
  if (!ADAPTER_NAME.test(name)) return ADAPTER_NAME_RULE;
  return RESERVED_NAMES.has(name) ? `'${name}' is reserved` : null;
}

export type PublishState = 'READY' | 'NEVER_VALIDATED' | 'STALE' | 'FAILED' | 'HAS_PROBLEMS';

/** The chip of each state in the draft list. */
export const PUBLISH_LABEL: Record<PublishState, string> = {
  READY: 'Ready',
  NEVER_VALIDATED: 'Not validated',
  STALE: 'Changed since validation',
  FAILED: 'Validation failed',
  HAS_PROBLEMS: 'Has problems',
};

/** The line of the publish bar for each state. */
export const PUBLISH_TEXT: Record<PublishState, string> = {
  READY: 'The last validation passed for exactly this content.',
  NEVER_VALIDATED: 'Validate the draft before publishing it.',
  STALE: 'The draft changed since its last validation; validate it again.',
  FAILED: 'The last validation failed; fix its problems and validate again.',
  HAS_PROBLEMS: 'The checks found problems in the saved files; fix them, then validate.',
};

/**
 * Whether the draft can be published: READY exactly when its last validation passed for its
 * current content and the fast checks find nothing. Fast-check problems come first, then a
 * missing, outdated or failed validation.
 */
export function publishState(draft: DraftInfo): PublishState {
  const last = draft.last_validation;
  if (draft.problems.length > 0) return 'HAS_PROBLEMS';
  if (last === null) return 'NEVER_VALIDATED';
  if (last.content_hash !== draft.content_hash) return 'STALE';
  return last.ok ? 'READY' : 'FAILED';
}

/** Whether a report (or anything else carrying a content hash) is of older content. */
export function isStale(report: Pick<ValidationReport, 'content_hash'>, draft: DraftInfo) {
  return report.content_hash !== draft.content_hash;
}
