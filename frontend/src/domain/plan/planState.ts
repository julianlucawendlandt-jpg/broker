// The Plan page's state (planning frontend spec 6): every field as the person typed it, and its
// three conversions: to and from the URL query (F-5), and to the request body. The browser's
// own checks (section 4) and the mapping of a service problem to its field are here too.
import type { PlanRequestBody, PresetInfo } from '../../api/service';
import { foldToEffect, parseAmount, percentToShare, toApiReal } from './units';

export const QUERY_VERSION = '1';
export const PLAN_ID = 'web';
export const DEFAULT_PRESET = 'placeholder';
export const REPLICATE_CHIPS = [2, 3, 4, 5, 6, 7, 8] as const;
export const MULTIPLIER_CHIPS = [0.5, 1, 2, 4, 8] as const;

export type TextField =
  | 'nUnits'
  | 'nBins'
  | 'nReplicates'
  | 'reads'
  | 'prevalence'
  | 'beta'
  | 'depthSpread'
  | 'nFolds'
  | 'seed'
  | 'fold'
  | 'target'
  | 'alpha'
  | 'perLibrary'
  | 'perMillion';
export type ChipField = 'replicates' | 'multipliers';
/** The fields a preset fills. */
export type PresetField = 'beta' | 'depthSpread' | 'baseline';
/** Everything a message can be shown under. */
export type FieldName = TextField | ChipField | 'baseline' | 'preset';

export interface PlanState {
  /** The chosen preset's name; null for "None: I'll enter every value". */
  preset: string | null;
  text: Readonly<Record<TextField, string>>;
  /** Replicate agreement's "No extra noise": beta is sent as "Infinity". */
  noExtraNoise: boolean;
  /** One read share per bin, as typed; null for "Even". */
  baseline: readonly string[] | null;
  replicates: readonly number[];
  multipliers: readonly number[];
  /** The preset fields the person set themselves, in PRESET_FIELDS order; all without one. */
  touched: readonly PresetField[];
}

type Kind = 'int' | 'number' | 'percent';

interface TextSpec {
  key: string; // its URL query key
  kind: Kind;
  default: string;
  /** Whether a parsed value is in the control's own range. */
  inRange: (x: number) => boolean;
  /** The message for a value outside it. */
  rule: string;
}

/** Every text field, in the order of the form (and of the URL query). */
export const TEXT_FIELDS: Readonly<Record<TextField, TextSpec>> = {
  nUnits: {
    key: 'units',
    kind: 'int',
    default: '10,000',
    inRange: (x) => x >= 1,
    rule: 'Enter a whole number of at least 1.',
  },
  nBins: {
    key: 'bins',
    kind: 'int',
    default: '4',
    inRange: (x) => x >= 2 && x <= 64,
    rule: 'Enter a whole number from 2 to 64.',
  },
  nReplicates: {
    key: 'reps',
    kind: 'int',
    default: '3',
    inRange: (x) => x >= 2,
    rule: 'Enter a whole number of at least 2.',
  },
  reads: {
    key: 'reads',
    kind: 'number',
    default: '20M',
    inRange: (x) => x > 0,
    rule: 'Enter a number above 0.',
  },
  prevalence: {
    key: 'prev',
    kind: 'percent',
    default: '5',
    inRange: (x) => x > 0 && x < 100,
    rule: 'Enter a percent between 0 and 100.',
  },
  beta: {
    key: 'beta',
    kind: 'number',
    default: '',
    inRange: (x) => x > 0,
    rule: 'Enter a number above 0.',
  },
  depthSpread: {
    key: 'spread',
    kind: 'number',
    default: '',
    inRange: (x) => x <= 3,
    rule: 'Enter a number from 0 to 3.',
  },
  nFolds: {
    key: 'folds',
    kind: 'int',
    default: '5',
    inRange: (x) => x >= 2 && x <= 50,
    rule: 'Enter a whole number from 2 to 50.',
  },
  seed: {
    key: 'seed',
    kind: 'int',
    default: '0',
    inRange: () => true,
    rule: 'Enter a whole number.',
  },
  fold: {
    key: 'fold',
    kind: 'number',
    default: '1.5',
    inRange: (x) => x > 1,
    rule: 'Enter a fold above 1 (a decrease as its inverse).',
  },
  target: {
    key: 'target',
    kind: 'percent',
    default: '80',
    inRange: (x) => x > 0 && x < 100,
    rule: 'Enter a percent between 0 and 100.',
  },
  alpha: {
    key: 'alpha',
    kind: 'number',
    default: '0.05',
    inRange: (x) => x > 0 && x < 0.5,
    rule: 'Enter a number between 0 and 0.5.',
  },
  perLibrary: {
    key: 'lib',
    kind: 'number',
    default: '0',
    inRange: () => true,
    rule: 'Enter a number of at least 0.',
  },
  perMillion: {
    key: 'mreads',
    kind: 'number',
    default: '0',
    inRange: () => true,
    rule: 'Enter a number of at least 0.',
  },
};
const TEXT_ORDER = Object.keys(TEXT_FIELDS) as TextField[];
export const PRESET_FIELDS: readonly PresetField[] = ['beta', 'depthSpread', 'baseline'];
const PRESET_TEXT = new Set<TextField>(['beta', 'depthSpread']);
const DEFAULT_REPLICATES = [2, 3, 4];
const DEFAULT_MULTIPLIERS = [0.5, 1, 2, 4];
const INFINITE = 'inf'; // beta's query value for "No extra noise"
const EVEN = 'even'; // baseline's query value for "Even"
const SHARES = ';'; // separates the baseline's shares in the query (a share may hold a comma)

export const DEFAULT_STATE: PlanState = {
  preset: DEFAULT_PRESET,
  text: Object.fromEntries(TEXT_ORDER.map((f) => [f, TEXT_FIELDS[f].default])) as Record<
    TextField,
    string
  >,
  noExtraNoise: false,
  baseline: null,
  replicates: DEFAULT_REPLICATES,
  multipliers: DEFAULT_MULTIPLIERS,
  touched: [],
};

// --- Parsing ------------------------------------------------------------------------------------

/** The number a field's text spells for its kind (a whole number for int), or null. */
export function parseField(field: TextField, text: string): number | null {
  const { kind } = TEXT_FIELDS[field];
  const trimmed = text.trim();
  const value = parseAmount(kind === 'percent' ? trimmed.replace(/\s*%$/, '') : trimmed);
  if (value === null) return null;
  return kind === 'int' && !Number.isInteger(value) ? null : value;
}

/** Whether the field's value is sent: a preset field only when the person set it. */
export function isSent(state: PlanState, field: TextField | PresetField): boolean {
  if (field === 'beta' && state.noExtraNoise) return false; // sent as "Infinity", not as text
  const preset = (PRESET_FIELDS as readonly string[]).includes(field);
  return !preset || state.touched.includes(field as PresetField);
}

function value(state: PlanState, field: TextField): number {
  const x = parseField(field, state.text[field]);
  if (x === null) throw new Error(`${field} is not a number; check browserProblems first`);
  return x;
}

// --- Edits --------------------------------------------------------------------------------------

const sortedTouched = (fields: Iterable<PresetField>): PresetField[] => {
  const set = new Set(fields);
  return PRESET_FIELDS.filter((f) => set.has(f));
};

/** The number of bins the state names, when it is one the control allows. */
function binCount(state: PlanState): number | null {
  const bins = parseField('nBins', state.text.nBins);
  return bins !== null && TEXT_FIELDS.nBins.inRange(bins) ? bins : null;
}

/** `shares` made one per bin: cut, or filled up with "1". */
function perBin(shares: readonly string[], bins: number): string[] {
  return Array.from({ length: bins }, (_, i) => shares[i] ?? '1');
}

/**
 * The text of a field as typed; a preset field becomes the person's own. A new number of bins
 * resizes a baseline the person entered, so it keeps one share per bin.
 */
export function editText(state: PlanState, field: TextField, text: string): PlanState {
  const touched = PRESET_TEXT.has(field)
    ? sortedTouched([...state.touched, field as PresetField])
    : state.touched;
  const next = { ...state, text: { ...state.text, [field]: text }, touched };
  const bins = binCount(next);
  if (field !== 'nBins' || next.baseline === null || bins === null) return next;
  return { ...next, baseline: perBin(next.baseline, bins) };
}

/** "No extra noise" on or off; beta becomes the person's own. Turning it on clears beta's text. */
export function setNoExtraNoise(state: PlanState, on: boolean): PlanState {
  return {
    ...state,
    noExtraNoise: on,
    text: on ? { ...state.text, beta: '' } : state.text,
    touched: sortedTouched([...state.touched, 'beta']),
  };
}

/** The baseline (null for Even); it becomes the person's own. */
function setBaseline(state: PlanState, baseline: readonly string[] | null): PlanState {
  return { ...state, baseline, touched: sortedTouched([...state.touched, 'baseline']) };
}

/** "Even" on (no baseline sent) or off (one share of 1 per bin, to be edited). */
export function setEven(state: PlanState, even: boolean): PlanState {
  if (even) return setBaseline(state, null);
  const bins = binCount(state) ?? Number(TEXT_FIELDS.nBins.default);
  return setBaseline(state, perBin(state.baseline ?? [], bins));
}

/** The share of bin `index` as typed. */
export function setShare(state: PlanState, index: number, text: string): PlanState {
  const shares = [...(state.baseline ?? [])];
  shares[index] = text;
  return setBaseline(state, shares);
}

/** A chip toggled on or off; the chips stay in ascending order. */
export function toggleChip(state: PlanState, field: ChipField, chip: number): PlanState {
  const now = state[field];
  const next = now.includes(chip) ? now.filter((c) => c !== chip) : [...now, chip];
  return { ...state, [field]: [...next].sort((a, b) => a - b) };
}

/**
 * The state as the form shows it: the preset fields the person did not set, from `preset`
 * (when its info is known). The body never sends those; the service fills them itself.
 */
export function withPreset(state: PlanState, preset: PresetInfo | undefined): PlanState {
  if (state.preset === null || preset === undefined) return state;
  const own = (f: PresetField) => state.touched.includes(f);
  const infinite = preset.beta === 'Infinity';
  const beta = own('beta')
    ? { text: state.text.beta, noExtraNoise: state.noExtraNoise }
    : { text: infinite ? '' : String(preset.beta), noExtraNoise: infinite };
  return {
    ...state,
    text: {
      ...state.text,
      beta: beta.text,
      depthSpread: own('depthSpread') ? state.text.depthSpread : String(preset.depth_spread),
    },
    noExtraNoise: beta.noExtraNoise,
    baseline: own('baseline') ? state.baseline : (preset.baseline?.map(String) ?? null),
  };
}

/**
 * Another preset. Choosing one drops what the person set for its fields (the preset fills
 * them); choosing None (null) keeps the values shown, which become the person's own.
 */
export function choosePreset(
  state: PlanState,
  name: string | null,
  current: PresetInfo | undefined,
): PlanState {
  if (name === null) {
    return { ...withPreset(state, current), preset: null, touched: [...PRESET_FIELDS] };
  }
  return {
    ...state,
    preset: name,
    text: { ...state.text, beta: '', depthSpread: '' },
    noExtraNoise: false,
    baseline: null,
    touched: [],
  };
}

// --- URL query ----------------------------------------------------------------------------------

const join = (xs: readonly number[]) => xs.join(',');
const sameList = (a: readonly number[], b: readonly number[]) => join(a) === join(b);

/**
 * The query of a state: the fields that differ from DEFAULT_STATE, keys in a fixed order, so
 * equal plans give equal URLs. The default plan is the empty query.
 */
export function toQuery(state: PlanState): string {
  const q = new URLSearchParams();
  if (state.preset !== DEFAULT_PRESET) q.set('preset', state.preset ?? '');
  const sentPreset = (f: PresetField) => state.preset !== null && state.touched.includes(f);
  for (const field of TEXT_ORDER) {
    const text = state.text[field];
    if (field === 'beta' && state.noExtraNoise) q.set('beta', INFINITE);
    else if (PRESET_TEXT.has(field) && sentPreset(field as PresetField))
      q.set(TEXT_FIELDS[field].key, text);
    else if (text !== TEXT_FIELDS[field].default) q.set(TEXT_FIELDS[field].key, text);
  }
  if (state.baseline !== null) q.set('base', state.baseline.join(SHARES));
  else if (sentPreset('baseline')) q.set('base', EVEN);
  if (!sameList(state.replicates, DEFAULT_REPLICATES)) q.set('rep', join(state.replicates));
  if (!sameList(state.multipliers, DEFAULT_MULTIPLIERS)) q.set('mult', join(state.multipliers));
  if (q.size === 0) return '';
  return `v=${QUERY_VERSION}&${q.toString()}`;
}

export interface QueryRead {
  state: PlanState;
  /** Set when a key was unknown or a value did not parse (its default is used instead). */
  notice: string | null;
}

export const QUERY_NOTICE =
  'Some settings in this link could not be read; their defaults are used instead.';

/** The chips a query value lists, or null unless every one is a number among `allowed`. */
function chips(text: string, allowed: readonly number[]): number[] | null {
  if (text === '') return [];
  const values = text.split(',').map((t) => parseAmount(t));
  if (values.some((v) => v === null || !allowed.includes(v))) return null;
  return [...new Set(values as number[])].sort((a, b) => a - b);
}

/** A URL query (with or without its "?") -> the state; see QueryRead. */
export function fromQuery(search: string): QueryRead {
  const q = new URLSearchParams(search);
  let bad = false;
  const known = new Set([
    'v',
    'preset',
    'base',
    'rep',
    'mult',
    ...TEXT_ORDER.map((f) => TEXT_FIELDS[f].key),
  ]);
  for (const key of q.keys()) if (!known.has(key)) bad = true;
  if (q.has('v') && q.get('v') !== QUERY_VERSION) bad = true;

  const preset = q.has('preset') ? q.get('preset') || null : DEFAULT_PRESET;
  const touched = new Set<PresetField>(preset === null ? PRESET_FIELDS : []);
  const text = { ...DEFAULT_STATE.text };
  let noExtraNoise = false;
  for (const field of TEXT_ORDER) {
    const raw = q.get(TEXT_FIELDS[field].key);
    if (raw === null) continue;
    if (field === 'beta' && raw === INFINITE) noExtraNoise = true;
    else if (
      parseField(field, raw) === null &&
      !(raw === '' && TEXT_FIELDS[field].default === '')
    ) {
      bad = true;
      continue;
    } else text[field] = raw;
    if (PRESET_TEXT.has(field)) touched.add(field as PresetField);
  }

  let baseline: string[] | null = null;
  const base = q.get('base');
  if (base !== null) {
    const shares = base === EVEN ? null : base.split(SHARES);
    if (shares?.some((s) => parseAmount(s) === null)) bad = true;
    else {
      baseline = shares;
      touched.add('baseline');
    }
  }

  const list = (key: string, allowed: readonly number[], fallback: number[]) => {
    const raw = q.get(key);
    const read = raw === null ? fallback : chips(raw, allowed);
    if (read === null) bad = true;
    return read ?? fallback;
  };
  const state: PlanState = {
    preset,
    text,
    noExtraNoise,
    baseline,
    replicates: list('rep', REPLICATE_CHIPS, DEFAULT_REPLICATES),
    multipliers: list('mult', MULTIPLIER_CHIPS, DEFAULT_MULTIPLIERS),
    touched: sortedTouched(touched),
  };
  return { state, notice: bad ? QUERY_NOTICE : null };
}

// --- Browser checks and the request body --------------------------------------------------------

export interface FieldProblem {
  field: FieldName;
  message: string;
}

/** Section 4's checks in the browser: an empty field, a non-number, a value out of range. */
export function browserProblems(state: PlanState): FieldProblem[] {
  const problems: FieldProblem[] = [];
  for (const field of TEXT_ORDER) {
    if (!isSent(state, field)) continue;
    const text = state.text[field];
    const parsed = parseField(field, text);
    if (text.trim() === '') problems.push({ field, message: 'Enter a value.' });
    else if (parsed === null) {
      const whole = TEXT_FIELDS[field].kind === 'int';
      problems.push({ field, message: whole ? 'Enter a whole number.' : 'Enter a number.' });
    } else if (!TEXT_FIELDS[field].inRange(parsed)) {
      problems.push({ field, message: TEXT_FIELDS[field].rule });
    }
  }
  if (state.baseline !== null && isSent(state, 'baseline')) {
    const shares = state.baseline.map((s) => parseAmount(s));
    const bins = parseField('nBins', state.text.nBins);
    if (shares.some((s) => s === null || s <= 0)) {
      problems.push({ field: 'baseline', message: 'Enter a share above 0 for every bin.' });
    } else if (bins !== null && shares.length !== bins) {
      problems.push({ field: 'baseline', message: 'Enter one share per bin.' });
    }
  }
  if (state.replicates.length === 0) {
    problems.push({ field: 'replicates', message: 'Choose at least one replicate count.' });
  }
  if (state.multipliers.length === 0) {
    problems.push({ field: 'multipliers', message: 'Choose at least one depth multiplier.' });
  }
  return problems;
}

/**
 * The body of POST /plans for a state without browser problems: the preset, every field without
 * a preset counterpart, and of beta, depth spread and baseline only those the person set.
 */
export function toBody(state: PlanState): PlanRequestBody {
  const scenario: PlanRequestBody['scenario'] = {
    n_units: value(state, 'nUnits'),
    n_bins: value(state, 'nBins'),
    n_replicates: value(state, 'nReplicates'),
    reads_per_library: value(state, 'reads'),
    prevalence: percentToShare(value(state, 'prevalence')),
    n_folds: value(state, 'nFolds'),
    seed: value(state, 'seed'),
  };
  if (state.noExtraNoise) scenario.beta = toApiReal(Infinity);
  else if (isSent(state, 'beta')) scenario.beta = value(state, 'beta');
  if (isSent(state, 'depthSpread')) scenario.depth_spread = value(state, 'depthSpread');
  if (state.baseline !== null && isSent(state, 'baseline')) {
    scenario.baseline = state.baseline.map((s) => parseAmount(s) ?? NaN);
  }
  return {
    plan: state.preset === null ? { id: PLAN_ID } : { id: PLAN_ID, preset: state.preset },
    scenario,
    question: {
      effect: foldToEffect(value(state, 'fold')),
      power_target: percentToShare(value(state, 'target')),
      alpha: value(state, 'alpha'),
    },
    design_space: { replicates: [...state.replicates], depth_multipliers: [...state.multipliers] },
    prices: {
      per_library: value(state, 'perLibrary'),
      per_million_reads: value(state, 'perMillion'),
    },
  };
}

// --- Service problems ---------------------------------------------------------------------------

const PATHS: Readonly<Record<string, FieldName>> = {
  'plan.preset': 'preset',
  'scenario.n_units': 'nUnits',
  'scenario.n_bins': 'nBins',
  'scenario.n_replicates': 'nReplicates',
  'scenario.reads_per_library': 'reads',
  'scenario.prevalence': 'prevalence',
  'scenario.beta': 'beta',
  'scenario.depth_spread': 'depthSpread',
  'scenario.baseline': 'baseline',
  'scenario.n_folds': 'nFolds',
  'scenario.seed': 'seed',
  'question.effect': 'fold',
  'question.power_target': 'target',
  'question.alpha': 'alpha',
  'design_space.replicates': 'replicates',
  'design_space.depth_multipliers': 'multipliers',
  'prices.per_library': 'perLibrary',
  'prices.per_million_reads': 'perMillion',
};

/** The field that shows a problem at `path` ("scenario.n_bins"), or null if none does. */
export function fieldOf(path: string): FieldName | null {
  return PATHS[path] ?? null;
}

/**
 * A PLAN_INVALID problem line ("scenario.n_bins: must be ...") as the field it belongs to and
 * its message; field null for a line no field shows (it goes to the page's problem box).
 */
export function placeProblem(line: string): FieldProblem | { field: null; message: string } {
  const colon = line.indexOf(': ');
  const path = colon < 0 ? '' : (line.slice(0, colon).split(/[\s[]/)[0] ?? '');
  const field = fieldOf(path);
  return field === null
    ? { field: null, message: line }
    : { field, message: line.slice(colon + 2) };
}
