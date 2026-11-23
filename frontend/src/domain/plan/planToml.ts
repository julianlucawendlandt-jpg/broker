// The plan.toml of a plan (planning frontend spec 5.5): the request exactly as sent, as the plan
// file `python -m data.plan` reads (docs/PLANNING_USAGE.md), so it reproduces the page's numbers.
import type { PlanRequestBody } from '../../api/service';

type Value = string | number | boolean | null | undefined | readonly (string | number)[];

/** A TOML value: strings quoted, an infinite number as `inf`, arrays inline. */
function tomlValue(value: Exclude<Value, null | undefined>): string {
  if (Array.isArray(value)) {
    const items: readonly (string | number)[] = value; // isArray narrows to any[]
    return `[${items.map((v) => tomlValue(v)).join(', ')}]`;
  }
  if (value === 'Infinity' || value === Infinity) return 'inf';
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) throw new Error(`${value} has no TOML form here`);
    // A float's shortest round-trip text; an integral float is written as a TOML integer,
    // which the plan file takes for every number.
    return String(value);
  }
  return JSON.stringify(value); // a JSON string is a TOML basic string
}

/** The plan file of a request body: its tables in body order, absent and null values left out. */
export function planToml(body: PlanRequestBody): string {
  const lines: string[] = [];
  for (const [table, fields] of Object.entries(body) as [string, Record<string, Value>][]) {
    if (lines.length > 0) lines.push('');
    lines.push(`[${table}]`);
    for (const [key, value] of Object.entries(fields)) {
      if (value === null || value === undefined) continue;
      lines.push(`${key} = ${tomlValue(value)}`);
    }
  }
  return `${lines.join('\n')}\n`;
}
