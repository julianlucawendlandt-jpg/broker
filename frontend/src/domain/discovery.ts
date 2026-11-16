// Feature discovery as the draft editor shows it (discovery spec 10.2,
// docs/DISCOVERY_SPEC_CHANGES.md): which entries discovery owns, the params form of a discovery
// module, the schemes it may run, whether a selection can be applied, a run's review and the
// panel's state.
import type {
  CandidateRow,
  Consumption,
  DiscoveryModuleInfo,
  DiscoveryRequest,
  DiscoveryState,
  DraftInfo,
  RunDetail,
  SchemeRequest,
  SchemeType,
  Selection,
} from '../api/service';
import { parseNumber, toNumber } from './real';
import type { TableRecord } from './tables';

/** Why the editor shows a discovered entry read-only. */
export const OWNED_TEXT = 'Written by discovery: apply or clear a discovery run to change it.';

/**
 * Whether a features or catalog entry of adapter.yaml (as parsed) is written by discovery: it
 * has `origin`, or (a feature) a `learned` source. Discovery replaces or removes such entries;
 * the editor shows them read-only.
 */
export function isOwned(entry: unknown): boolean {
  if (typeof entry !== 'object' || entry === null) return false;
  const { origin, source } = entry as { origin?: unknown; source?: unknown };
  return (
    origin !== undefined || (typeof source === 'object' && source !== null && 'learned' in source)
  );
}

/**
 * Which hypotheses the editor shows (discovery spec 10.3): hand-written, discovered or both. It
 * filters the outline and shows or hides the Discovery panel; it never changes the adapter.
 */
export type HypothesesMode = 'manual' | 'discovered' | 'both';

export const HYPOTHESES_MODES: readonly { id: HypothesesMode; title: string }[] = [
  { id: 'manual', title: 'Manual' },
  { id: 'discovered', title: 'Discovered' },
  { id: 'both', title: 'Both' },
];

export function isHypothesesMode(value: string | null): value is HypothesesMode {
  return HYPOTHESES_MODES.some((m) => m.id === value);
}

/** Whether an entry shows in `mode`, given whether discovery owns it. */
export const shownIn = (mode: HypothesesMode, owned: boolean): boolean =>
  mode === 'both' || (mode === 'discovered') === owned;

// --- The params form ----------------------------------------------------------------------------

interface FieldBase {
  name: string;
  label: string; // the schema's title, else the name
  description: string | null;
  required: boolean;
}

export type FieldModel =
  | (FieldBase & {
      kind: 'number' | 'integer';
      default: number | null;
      min: number | null;
      max: number | null;
    })
  | (FieldBase & { kind: 'boolean'; default: boolean | null })
  | (FieldBase & { kind: 'enum'; options: string[]; default: string | null });

/** A params schema outside the subset the form supports (the server refuses those modules). */
export class UnsupportedSchema extends Error {
  constructor(readonly problems: string[]) {
    super(`unsupported params schema: ${problems.join('; ')}`);
    this.name = 'UnsupportedSchema';
  }
}

const SCHEMA_KEYWORDS = new Set([
  'type',
  'properties',
  'required',
  'additionalProperties',
  'title',
  'description',
]);
const PROPERTY_KEYWORDS = new Set(['type', 'title', 'description', 'minimum', 'maximum', 'enum']);

type Json = Record<string, unknown>;

function isRecord(x: unknown): x is Json {
  return typeof x === 'object' && x !== null && !Array.isArray(x);
}

const finite = (x: unknown): x is number => typeof x === 'number' && Number.isFinite(x);

function field(name: string, prop: Json, value: unknown, required: boolean): FieldModel {
  const base: FieldBase = {
    name,
    label: typeof prop.title === 'string' ? prop.title : name,
    description: typeof prop.description === 'string' ? prop.description : null,
    required,
  };
  switch (prop.type) {
    case 'number':
    case 'integer':
      return {
        ...base,
        kind: prop.type,
        default: finite(value) ? value : null,
        min: finite(prop.minimum) ? prop.minimum : null,
        max: finite(prop.maximum) ? prop.maximum : null,
      };
    case 'boolean':
      return { ...base, kind: 'boolean', default: typeof value === 'boolean' ? value : null };
    default: {
      const options = (prop.enum as string[]).slice();
      return {
        ...base,
        kind: 'enum',
        options,
        default: typeof value === 'string' && options.includes(value) ? value : null,
      };
    }
  }
}

/** Why a property is outside the subset; [] if it is inside. */
function propertyProblems(path: string, prop: unknown): string[] {
  if (!isRecord(prop) || !['number', 'integer', 'boolean', 'string'].includes(String(prop.type))) {
    return [`${path}: type must be number, integer, boolean or string`];
  }
  const problems = Object.keys(prop)
    .filter((k) => !PROPERTY_KEYWORDS.has(k))
    .map((k) => `${path}.${k}: unsupported keyword`);
  const { enum: options } = prop;
  if (prop.type === 'string') {
    const ok =
      Array.isArray(options) && options.length > 0 && options.every((o) => typeof o === 'string');
    if (!ok) problems.push(`${path}: a string needs a non-empty enum of strings`);
  } else if (options !== undefined) {
    problems.push(`${path}.enum: only a string takes an enum`);
  }
  if (
    (prop.type === 'boolean' || prop.type === 'string') &&
    ('minimum' in prop || 'maximum' in prop)
  ) {
    problems.push(`${path}: a ${prop.type} has no minimum or maximum`);
  }
  return problems;
}

/**
 * The fields of a module's params form, in the schema's property order, each with its default
 * from `defaults`. The schema must be the subset the server checks (an object of number,
 * integer, boolean and string-enum properties); anything else throws UnsupportedSchema.
 */
export function paramsFormModel(schema: unknown, defaults: Json): FieldModel[] {
  if (!isRecord(schema) || schema.type !== 'object') {
    throw new UnsupportedSchema(['the schema must be {type: object, properties: ...}']);
  }
  const problems = Object.keys(schema)
    .filter((k) => !SCHEMA_KEYWORDS.has(k))
    .map((k) => `${k}: unsupported keyword`);
  const properties = schema.properties ?? {};
  if (!isRecord(properties))
    throw new UnsupportedSchema([...problems, 'properties: not a mapping']);
  if ((schema.additionalProperties ?? false) !== false) {
    problems.push('additionalProperties: only false is supported');
  }
  const required = schema.required ?? [];
  const names = Object.keys(properties);
  if (!Array.isArray(required) || !required.every((r) => names.includes(String(r)))) {
    problems.push('required: must list declared properties');
  }
  for (const name of names)
    problems.push(...propertyProblems(`properties.${name}`, properties[name]));
  if (problems.length > 0) throw new UnsupportedSchema(problems);
  const needed = new Set((required as unknown[]).map(String));
  return names.map((name) =>
    field(name, properties[name] as Json, defaults[name], needed.has(name)),
  );
}

export type FieldValue = string | boolean;

/** The form's first values: each field's default (a number as text; else the first option). */
export function initialValues(fields: readonly FieldModel[]): Record<string, FieldValue> {
  return Object.fromEntries(
    fields.map((f): [string, FieldValue] => {
      switch (f.kind) {
        case 'boolean':
          return [f.name, f.default ?? false];
        case 'enum':
          return [f.name, f.default ?? f.options[0] ?? ''];
        default:
          return [f.name, f.default === null ? '' : String(f.default)];
      }
    }),
  );
}

export type ParamsCheck =
  { ok: true; params: Record<string, unknown> } | { ok: false; problems: string[] };

/**
 * The params the form's values send, or why they cannot be sent. An empty number field is left
 * out (the module's default applies) unless it is required; the server checks again.
 */
export function paramsOf(
  fields: readonly FieldModel[],
  values: Readonly<Record<string, FieldValue>>,
): ParamsCheck {
  const params: Record<string, unknown> = {};
  const problems: string[] = [];
  for (const f of fields) {
    const value = values[f.name];
    if (f.kind !== 'number' && f.kind !== 'integer') {
      if (value !== undefined) params[f.name] = value;
      continue;
    }
    const text = typeof value === 'string' ? value.trim() : '';
    if (text === '') {
      if (f.required) problems.push(`${f.label}: required`);
      continue;
    }
    const x = parseNumber(text);
    const range = `${f.min ?? '−∞'} .. ${f.max ?? '∞'}`;
    if (x === null || !Number.isFinite(x) || (f.kind === 'integer' && !Number.isInteger(x))) {
      problems.push(`${f.label}: ${f.kind === 'integer' ? 'an integer' : 'a number'} in ${range}`);
    } else if ((f.min !== null && x < f.min) || (f.max !== null && x > f.max)) {
      problems.push(`${f.label}: in ${range}`);
    } else {
      params[f.name] = x;
    }
  }
  return problems.length === 0 ? { ok: true, params } : { ok: false, problems };
}

// --- Schemes and selections ---------------------------------------------------------------------

const SCHEME_ORDER: readonly SchemeType[] = ['adaptive', 'blind'];

/**
 * The schemes the module may run, as offered: adaptive, blind (a module that never sees
 * profiles), then any certified one by name. `insample` is for calibration and never offered.
 */
export function allowedSchemes(info: DiscoveryModuleInfo): SchemeType[] {
  const allowed = info.allowed_schemes.filter((s) => s !== 'insample') as SchemeType[];
  const known = SCHEME_ORDER.filter((s) => allowed.includes(s));
  const others = allowed.filter((s) => !SCHEME_ORDER.includes(s)).sort();
  return [...known, ...others];
}

export type SelectionCheck = { ok: true; keys: string[] } | { ok: false; reason: string };

/**
 * Whether `selection` can be applied to a run with these candidate rows, as the server decides
 * (apply_run): the keys it selects, in order, or why it is refused (CANDIDATE_UNKNOWN).
 */
export function selectionValid(
  rows: readonly CandidateRow[],
  selection: Selection,
): SelectionCheck {
  const kept = rows.filter((r) => r.status !== 'DROPPED');
  const status = new Map(kept.map((r) => [r.key, r.status]));
  let keys: string[];
  switch (selection.kind) {
    case 'keys': {
      keys = [...new Set(selection.keys)];
      const dropped = new Set(rows.filter((r) => r.status === 'DROPPED').map((r) => r.key));
      const bad = keys.find((k) => !status.has(k));
      if (bad !== undefined) {
        return {
          ok: false,
          reason: dropped.has(bad) ? `${bad} was dropped` : `${bad} is not a candidate of the run`,
        };
      }
      break;
    }
    case 'top_n': {
      if (!Number.isInteger(selection.n) || selection.n < 1) {
        return { ok: false, reason: 'choose at least one candidate' };
      }
      keys = kept.slice(0, selection.n).map((r) => r.key);
      if (!(selection.include_weak ?? false) && keys.some((k) => status.get(k) === 'WEAK')) {
        return {
          ok: false,
          reason: `the top ${selection.n} include WEAK candidates; include WEAK ones or choose fewer`,
        };
      }
      break;
    }
    case 'all_strong':
      keys = kept
        .filter((r) => (selection.include_weak ?? false) || r.status === 'STRONG')
        .map((r) => r.key);
      break;
  }
  return keys.length === 0
    ? { ok: false, reason: 'the selection holds no candidate' }
    : { ok: true, keys };
}

/** How many WEAK candidates a selection adds: each is one more hypothesis to test. */
export function weakSelected(rows: readonly CandidateRow[], keys: readonly string[]): number {
  const weak = new Set(rows.filter((r) => r.status === 'WEAK').map((r) => r.key));
  return keys.filter((k) => weak.has(k)).length;
}

/** What selecting `n` WEAK candidates costs (null: none selected). */
export function weakCostText(n: number): string | null {
  if (n === 0) return null;
  const them = n === 1 ? '1 WEAK candidate' : `${n} WEAK candidates`;
  return `Adds ${them}: each is one more hypothesis the analysis tests, so every hypothesis needs stronger evidence.`;
}

// --- A run's review -----------------------------------------------------------------------------

export const CANDIDATE_COLUMNS = [
  'key',
  'label',
  'status',
  'strength',
  'first_step',
  'score',
  'support',
  'feature',
] as const;

/** The candidate table's rows; a dropped candidate shows why as its status. */
export function candidateRecords(rows: readonly CandidateRow[]): TableRecord[] {
  return rows.map((r) => ({
    key: r.key,
    label: r.label,
    status: r.drop_reason === null ? r.status : `${r.status} (${r.drop_reason})`,
    strength: toNumber(r.strength),
    first_step: r.first_step,
    score: toNumber(r.score),
    support: r.support,
    feature: r.feature_name_preview,
  }));
}

const STOP_TEXT: Record<Consumption['stop'], string> = {
  SATURATED: 'the strengths settled',
  CAP: 'it reached the cap',
  EMPTY: 'no candidate was found',
};

/** How much of the discovery data a run used and why it stopped. */
export function consumptionText(c: Consumption): string {
  const share = toNumber(c.fraction) ?? 0;
  const steps = c.steps === 1 ? '1 step' : `${c.steps} steps`;
  return `Used ${Math.round(share * 100)}% of the discovery units (${c.n_units}) in ${steps}; it stopped because ${STOP_TEXT[c.stop]}.`;
}

/** What a run's candidate scores measure, as its module describes it; null for a module the
 * service no longer offers. */
export function scoreText(modules: readonly DiscoveryModuleInfo[], name: string): string | null {
  const info = modules.find((m) => m.name === name);
  return info === undefined ? null : `Score: ${info.score_description}.`;
}

interface SchemeRecord {
  type: SchemeType;
  seed: number;
  cap: number;
  schedule: number[];
  strength: SchemeRequest['strength'];
  saturation_tol: number;
  redundancy_rho?: number; // absent in runs recorded before EC-08
}

/**
 * The request that runs a run's module, params, scheme and sequence field again (re-running a
 * stale run). A blind run records one step of every unit; its request leaves cap and schedule
 * to their defaults. `max_candidates` is not recorded in the review: the default applies.
 */
export function rerunRequest(detail: RunDetail): DiscoveryRequest {
  const s = detail.scheme as unknown as SchemeRecord;
  const common = {
    type: s.type,
    seed: s.seed,
    strength: s.strength,
    saturation_tol: s.saturation_tol,
    ...(s.redundancy_rho === undefined ? {} : { redundancy_rho: s.redundancy_rho }),
  };
  const scheme: SchemeRequest =
    s.type === 'adaptive' ? { ...common, cap: s.cap, schedule: s.schedule } : common;
  return {
    module: detail.module.name,
    params: detail.params,
    scheme,
    sequence_field: detail.sequence_field,
  };
}

// --- The panel's state --------------------------------------------------------------------------

export type DiscoveryStatus =
  | 'RUNNING' // a discovery job runs on the draft
  | 'STALE' // the applied (else the newest) run read data stages that changed since
  | 'APPLIED' // a run is applied and current
  | 'NO_DATA' // runs to review, but no discovery data to run again
  | 'NONE' // no discovery data and no run
  | 'PROPOSED' // a run waits for review
  | 'READY'; // discovery data and no run yet

/** The discovery panel's state of a draft: the first of the statuses above that holds. */
export function discoveryStatus(draft: DraftInfo, state: DiscoveryState): DiscoveryStatus {
  if (draft.active_job?.kind === 'discover') return 'RUNNING';
  const applied = draft.discovery;
  const newest = state.runs[0];
  if (applied?.stale === true || (applied === null && newest?.stale === true)) return 'STALE';
  if (applied !== null) return 'APPLIED';
  if (draft.discovery_data === null) return newest === undefined ? 'NONE' : 'NO_DATA';
  return newest === undefined ? 'READY' : 'PROPOSED';
}
