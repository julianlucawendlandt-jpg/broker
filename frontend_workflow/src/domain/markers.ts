// Markers: the hypotheses of the workflow-runs adapter, read as something a person recognises.
//
// The adapter names them (data/adapters/workflow.py):
//   version                 which version of the workflow ran
//   case.<attr>             a case input; "case.x=v" (one value against the rest),
//                           "case.x>m" (above the median m), or "case.x" (boolean or levels)
//   step.<field>: <body>    a step pattern found by discovery (data/steps.py pattern_label):
//                           "[a > b > c]"  consecutive steps take the values a, b, c
//                           "[a] then [b] 2-3 steps later"  a, and b two or three steps after
// <field> "step" is the node name, so its patterns are paths through the workflow.

export type MarkerKind = 'input' | 'path' | 'data' | 'version';

export const KIND_TITLE: Record<MarkerKind, string> = {
  input: 'Case inputs',
  path: 'Paths through the workflow',
  data: 'Values recorded in steps',
  version: 'Workflow version',
};

export const KIND_BLURB: Record<MarkerKind, string> = {
  input: 'Properties of the case a run worked on, fixed before the run started.',
  path: 'Sequences of nodes that ran, found automatically in a separate set of runs.',
  data: 'Values that nodes produced or received, found automatically in a separate set of runs.',
  version: 'Which version of the workflow handled the run.',
};

export const KIND_ORDER: MarkerKind[] = ['input', 'version', 'path', 'data'];

/** One element of a step pattern. */
export interface Token {
  raw: string;
  /** "absent": the step did not record the field (N/A in the pattern). */
  kind: 'value' | 'absent' | 'text';
  /** For a text class "<text Sd>": what it stands for. */
  note?: string;
}

export interface Marker {
  name: string;
  kind: MarkerKind;
  /** Short title: the attribute, the field, or "Version". */
  subject: string;
  /** A plain sentence: what a run has when it carries this marker. */
  sentence: string;
  /** Step patterns: the elements, in order; for a gapped pair, two groups and the gap. */
  sequence?: Token[];
  then?: { first: Token[]; second: Token[]; gap: string };
  /** A pattern name cut or made unique by discovery ("... #a1b2c3"). */
  suffix?: string;
}

const TEXT_SIZE: Record<string, string> = {
  S: 'under 20 characters',
  M: '20 to 199 characters',
  L: '200 characters or more',
};

export function token(raw: string): Token {
  const text = /^<text ([SML])([dt])>$/.exec(raw);
  if (text) {
    const size = TEXT_SIZE[text[1] ?? ''] ?? '';
    const what = text[2] === 'd' ? 'mostly digits' : 'mostly not digits';
    return { raw, kind: 'text', note: `a text of ${size}, ${what}` };
  }
  if (raw === 'N/A') return { raw, kind: 'absent' };
  return { raw, kind: 'value' };
}

function tokens(list: string): Token[] {
  return list.split(' > ').map(token);
}

function describeTokens(ts: Token[]): string {
  return ts
    .map((t) =>
      t.kind === 'absent' ? '(not recorded)' : t.kind === 'text' ? `‹${t.note}›` : `“${t.raw}”`,
    )
    .join(' → ');
}

/** "case.language=de" -> ["language", "= de"]; "case.pages>3" -> ["pages", "> 3"]. */
function splitAttribute(rest: string): { attr: string; condition: string | null } {
  const m = /^([^=>]+)(=|>)(.+)$/.exec(rest);
  if (!m) return { attr: rest, condition: null };
  return { attr: m[1] ?? rest, condition: `${m[2]} ${m[3]}` };
}

export function parseMarker(name: string): Marker {
  if (name === 'version') {
    return {
      name,
      kind: 'version',
      subject: 'Version',
      sentence: 'Which version of the workflow ran.',
    };
  }
  if (name.startsWith('case.')) {
    const { attr, condition } = splitAttribute(name.slice(5));
    const sentence =
      condition === null
        ? `The case input “${attr}” (each value compared with the most common one, or true against false).`
        : condition.startsWith('>')
          ? `The case input “${attr}” is above ${condition.slice(2)} (the median).`
          : `The case input “${attr}” is “${condition.slice(2)}” (against every other value).`;
    return { name, kind: 'input', subject: condition ? `${attr} ${condition}` : attr, sentence };
  }
  if (name.startsWith('step.')) {
    let rest = name.slice(5);
    let suffix: string | undefined;
    const tail = / #([0-9a-f]{6}|\d+)$/.exec(rest);
    if (tail) {
      suffix = tail[1];
      rest = rest.slice(0, tail.index);
    }
    const colon = rest.indexOf(': ');
    const field = colon >= 0 ? rest.slice(0, colon) : rest;
    const body = colon >= 0 ? rest.slice(colon + 2) : '';
    const kind: MarkerKind = field === 'step' ? 'path' : 'data';
    const subject = field === 'step' ? 'Node path' : field;
    const gapped = /^\[(.*)\] then \[(.*)\] (\d+-\d+) steps later$/.exec(body);
    if (gapped) {
      const first = tokens(gapped[1] ?? '');
      const second = tokens(gapped[2] ?? '');
      const gap = gapped[3] ?? '';
      const what = field === 'step' ? 'node' : `“${field}”`;
      return {
        name,
        kind,
        subject,
        suffix,
        then: { first, second, gap },
        sentence: `${what} ${describeTokens(first)}, then ${describeTokens(second)} ${gap} steps later.`,
      };
    }
    const seq = /^\[(.*)\]$/.exec(body);
    if (seq) {
      const sequence = tokens(seq[1] ?? '');
      const sentence =
        field === 'step'
          ? sequence.length === 1
            ? `The node ${describeTokens(sequence)} ran.`
            : `These nodes ran one after the other: ${describeTokens(sequence)}.`
          : sequence.length === 1
            ? `A step recorded “${field}” as ${describeTokens(sequence)}.`
            : `Consecutive steps recorded “${field}” as ${describeTokens(sequence)}.`;
      return { name, kind, subject, suffix, sequence, sentence };
    }
    return { name, kind, subject, suffix, sentence: `Step pattern: ${body || rest}` };
  }
  return { name, kind: 'input', subject: name, sentence: name };
}
