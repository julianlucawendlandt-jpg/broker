/** Minimaler TSV-Leser fuer die Tabellen aus `berlin/out/`. Erste Zeile sind die Spaltennamen. */
export type Row = Record<string, string>;

export function parseTsv(text: string): Row[] {
  const lines = text.replace(/\r\n?/g, '\n').split('\n').filter((l) => l.length > 0);
  const head = lines[0];
  if (head === undefined) return [];
  const cols = head.split('\t');
  return lines.slice(1).map((line) => {
    const cells = line.split('\t');
    const row: Row = {};
    cols.forEach((c, i) => {
      row[c] = cells[i] ?? '';
    });
    return row;
  });
}

/** Zahl aus einer Zelle; leer oder unlesbar ergibt null, nie heimlich 0. */
export function num(row: Row | undefined, key: string): number | null {
  const raw = row?.[key];
  if (raw === undefined || raw.trim() === '') return null;
  const v = Number(raw);
  return Number.isFinite(v) ? v : null;
}

/** Zahl aus einer Zelle, wenn der Aufrufer weiss, dass sie da sein muss. */
export function numOr(row: Row | undefined, key: string, fallback = 0): number {
  return num(row, key) ?? fallback;
}

export function bool(row: Row | undefined, key: string): boolean {
  return (row?.[key] ?? '').toUpperCase() === 'TRUE';
}
