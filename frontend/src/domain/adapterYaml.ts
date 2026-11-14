// Reading adapter.yaml to navigate it, never to judge it (builder spec 5.3): the outline of its
// parameters, features, catalog and Starlark functions, and where Starlark defines a function.
import { isMap, isScalar, isSeq, LineCounter, parseDocument, visit, type Node } from 'yaml';

/** A name in a file and its 1-based line. */
export interface Located {
  name: string;
  line: number;
}

export interface Outline {
  params: Located[];
  features: Located[];
  catalog: Located[];
  functions: Located[]; // every starlark.function value
  error: { line: number; message: string } | null; // the first YAML syntax error
}

/**
 * The outline of adapter.yaml's text. Never throws (the parser collects syntax errors): with a
 * YAML syntax error, only what lies before the error's line is listed, and `error` names it.
 */
export function outline(text: string): Outline {
  const lines = new LineCounter();
  const doc = parseDocument(text, { lineCounter: lines, prettyErrors: false });
  const lineOf = (node: Node) => lines.linePos(node.range?.[0] ?? 0).line;
  const first = doc.errors[0];
  const error =
    first === undefined ? null : { line: lines.linePos(first.pos[0]).line, message: first.message };
  const before = (item: Located) => error === null || item.line < error.line;
  const named = (node: unknown): Located | null => {
    if (!isScalar(node) || node.value === null) return null;
    const { value } = node;
    return { name: typeof value === 'string' ? value : JSON.stringify(value), line: lineOf(node) };
  };
  const root = doc.contents;
  const top = (key: string): unknown => (isMap(root) ? root.get(key, true) : undefined);

  const params = top('params');
  const keys = isMap(params) ? params.items.map((pair) => named(pair.key)) : [];
  const nameOf = (item: unknown) => (isMap(item) ? named(item.get('name', true)) : null);
  const list = (key: string) => {
    const seq = top(key);
    return isSeq(seq) ? seq.items.map(nameOf) : [];
  };

  const functions: (Located | null)[] = [];
  visit(doc, {
    Pair(_, pair) {
      if (isScalar(pair.key) && pair.key.value === 'starlark' && isMap(pair.value)) {
        functions.push(named(pair.value.get('function', true)));
      }
    },
  });

  const keep = (items: (Located | null)[]) =>
    items.filter((x): x is Located => x !== null && before(x));
  return {
    params: keep(keys),
    features: keep(list('features')),
    catalog: keep(list('catalog')),
    functions: keep(functions),
    error,
  };
}

const DEF = /^def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(/;

/** Every top-level `def name(` of a Starlark text: a line scan, not a parser. */
export function starlarkDefs(text: string): Located[] {
  return text.split('\n').flatMap((line, i) => {
    const m = DEF.exec(line);
    return m?.[1] === undefined ? [] : [{ name: m[1], line: i + 1 }];
  });
}

/** Where the first of `files` defines `name` (from a YAML function name to its code). */
export function findDefinition(
  name: string,
  files: readonly { path: string; text: string }[],
): { path: string; line: number } | null {
  for (const { path, text } of files) {
    const def = starlarkDefs(text).find((d) => d.name === name);
    if (def !== undefined) return { path, line: def.line };
  }
  return null;
}
