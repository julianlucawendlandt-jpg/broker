// The settings form model (spec 5.5). Values are the AnalysisSettings mapping; the form edits
// them as text (lists comma-separated, objects as JSON), and the schema parses that text.
import { z } from 'zod';

import type { AdapterInfo, AnalysisSettings, Dataset, SettingInfo } from '../api/service';
import { parseNumber } from './real';

/** An [analysis] mapping: the adapter's settings, the manifest's keys, or edits of them. */
export type SettingsValues = Record<string, unknown>;
/** A form field: text for every setting, the checked names for the hypotheses. */
export type FieldValue = string | string[];
export type FormValues = Record<string, FieldValue>;

export const HYPOTHESES = 'hypotheses';
const UNIT_INTERVAL = new Set(['alpha', 'power_target']); // in (0, 1)
const AT_LEAST_ONE = new Set(['n_perm', 'n_boot', 'n_sim', 'min_total']);

/** The adapter's defaults, overridden by the manifest's [analysis] keys (unknown keys kept). */
export function initialSettings(adapter: AdapterInfo, ds: Dataset): SettingsValues {
  const defaults = Object.fromEntries(adapter.settings.map((s) => [s.name, s.default]));
  return { ...defaults, ...ds.manifest_analysis };
}

/** Manifest keys the adapter does not offer as settings: shown, never edited or sent. */
export function readOnlyKeys(adapter: AdapterInfo, values: SettingsValues): string[] {
  const known = new Set(adapter.settings.map((s) => s.name));
  return Object.keys(values).filter((k) => !known.has(k));
}

/** A value as the text a user reads and edits. */
export function formatValue(value: unknown): string {
  if (value === null || value === undefined) return '';
  if (Array.isArray(value)) return value.map(formatValue).join(', ');
  if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') {
    return String(value);
  }
  return JSON.stringify(value) ?? '';
}

export function toFormValues(adapter: AdapterInfo, values: SettingsValues): FormValues {
  return Object.fromEntries(
    adapter.settings.map((s): [string, FieldValue] => {
      const value = values[s.name];
      if (s.name === HYPOTHESES) {
        return [s.name, Array.isArray(value) ? value.map((v: unknown) => String(v)) : []];
      }
      return [s.name, formatValue(value)];
    }),
  );
}

/** Text from a form field -> the value its type takes; anything else passes unchanged. */
function fromText(type: SettingInfo['type']) {
  return (raw: unknown): unknown => {
    if (typeof raw !== 'string') return raw;
    const text = raw.trim();
    switch (type) {
      case 'int':
      case 'float':
        return text === '' ? undefined : (parseNumber(text) ?? text);
      case 'int|null':
        return text === '' ? null : (parseNumber(text) ?? text);
      case 'str|null':
        return text === '' ? null : text;
      case 'str':
        return text;
      case 'list':
        return text === ''
          ? []
          : text
              .split(',')
              .map((t) => t.trim())
              .filter((t) => t !== '')
              .map((t) => parseNumber(t) ?? t);
      case 'object':
        try {
          return JSON.parse(text) as unknown;
        } catch {
          return text;
        }
    }
  };
}

function valueSchema(setting: SettingInfo, ds: Dataset): z.ZodType {
  const { name, type } = setting;
  const integer = () => {
    const n = z.number({ error: 'a whole number' }).int({ error: 'a whole number' });
    return AT_LEAST_ONE.has(name) ? n.min(1, { error: 'at least 1' }) : n;
  };
  const real = () => {
    const n = z.number({ error: 'a finite number' });
    return UNIT_INTERVAL.has(name)
      ? n.gt(0, { error: 'between 0 and 1' }).lt(1, { error: 'between 0 and 1' })
      : n;
  };
  if (name === HYPOTHESES) {
    const available = new Set(ds.hypotheses.map((h) => h.name));
    return z
      .array(z.string())
      .min(1, { error: 'choose at least one hypothesis' })
      .refine((hs) => hs.every((h) => available.has(h)), {
        error: 'only hypotheses the dataset offers',
      });
  }
  switch (setting.type) {
    case 'int':
      return integer();
    case 'float':
      return real();
    case 'str':
      return z.string({ error: 'a text' });
    case 'int|null':
      return integer().nullable();
    case 'str|null':
      return z.string({ error: 'a text' }).nullable();
    case 'list':
      return z.array(z.union([z.number(), z.string()]), { error: 'a comma-separated list' });
    case 'object':
      return z.record(z.string(), z.unknown(), { error: 'a JSON object' });
  }
  throw new Error(`setting ${name} has an unknown type ${String(type)}`);
}

/**
 * The schema of the settings an adapter offers: each field accepts its value or the form's
 * text for it. Range checks only where the meaning is certain; the rest is the server's.
 */
export function settingsSchema(adapter: AdapterInfo, ds: Dataset) {
  return z.object(
    Object.fromEntries(
      adapter.settings.map((s) => [s.name, z.preprocess(fromText(s.type), valueSchema(s, ds))]),
    ),
  );
}

/** JSON with object keys sorted: equal values give equal text (cache keys, comparisons). */
export function stableJson(value: unknown): string {
  return JSON.stringify(value, (_key, v: unknown) =>
    v !== null && typeof v === 'object' && !Array.isArray(v)
      ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)))
      : v,
  );
}

const same = (a: unknown, b: unknown): boolean => stableJson(a) === stableJson(b);

/** The keys of `edited` whose value differs from `base` (lists compare in order). */
export function diffSettings(base: SettingsValues, edited: SettingsValues): AnalysisSettings {
  const changed = Object.entries(edited).filter(([k, v]) => !same(base[k], v));
  // The keys are the adapter's settings, which are the fields of AnalysisSettings (API AC-13).
  return Object.fromEntries(changed);
}

export function describeChange(key: string, base: unknown, edited: unknown): string {
  const show = (v: unknown) => (v === null || v === undefined ? 'none' : formatValue(v));
  return `${key}: ${show(base)} → ${show(edited)}`;
}
