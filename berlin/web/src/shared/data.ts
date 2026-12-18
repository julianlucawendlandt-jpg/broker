/** Laden der Ergebnisdateien. Sie liegen als Kopie des Laufs unter public/data/. */
import { useEffect, useState } from 'react';
import { parseTsv, type Row } from './tsv';

const base = import.meta.env.BASE_URL;

export const dataUrl = (dir: string, file: string): string => `${base}data/${dir}/${file}`;

export interface Loaded<T> {
  data: T | null;
  error: string | null;
}

/** Laedt mehrere TSV-Dateien eines Use Case auf einmal. */
export function useTables<K extends string>(dir: string, files: Record<K, string>): Loaded<Record<K, Row[]>> {
  const [state, setState] = useState<Loaded<Record<K, Row[]>>>({ data: null, error: null });
  const keys = Object.keys(files).join('|');
  const vals = Object.values(files).join('|');

  useEffect(() => {
    let alive = true;
    const entries = Object.entries(files) as [K, string][];
    Promise.all(
      entries.map(async ([key, file]) => {
        const res = await fetch(dataUrl(dir, file));
        if (!res.ok) throw new Error(`${file}: HTTP ${res.status}`);
        return [key, parseTsv(await res.text())] as const;
      }),
    )
      .then((pairs) => {
        if (alive) setState({ data: Object.fromEntries(pairs) as Record<K, Row[]>, error: null });
      })
      .catch((e: unknown) => {
        if (alive) setState({ data: null, error: e instanceof Error ? e.message : String(e) });
      });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dir, keys, vals]);

  return state;
}

export interface Provenance {
  use_case: string;
  written_at: string;
  settings: Record<string, unknown>;
  sources: Record<string, string>;
  notes?: string[];
  files?: Record<string, unknown>;
  core?: Record<string, unknown>;
}

export function useProvenance(dir: string): Loaded<Provenance> {
  const [state, setState] = useState<Loaded<Provenance>>({ data: null, error: null });
  useEffect(() => {
    let alive = true;
    fetch(dataUrl(dir, 'provenance.json'))
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((d: Provenance) => alive && setState({ data: d, error: null }))
      .catch((e: unknown) => alive && setState({ data: null, error: e instanceof Error ? e.message : String(e) }));
    return () => {
      alive = false;
    };
  }, [dir]);
  return state;
}

/** Zeilen nach einer Spalte gruppieren, Reihenfolge des Auftretens bleibt erhalten. */
export function groupBy(rows: Row[], key: string): Map<string, Row[]> {
  const out = new Map<string, Row[]>();
  for (const r of rows) {
    const k = r[key] ?? '';
    const list = out.get(k);
    if (list) list.push(r);
    else out.set(k, [r]);
  }
  return out;
}

/** Eindeutige Werte einer Spalte in der Reihenfolge des Auftretens. */
export const distinct = (rows: Row[], key: string): string[] => [...new Set(rows.map((r) => r[key] ?? ''))];
