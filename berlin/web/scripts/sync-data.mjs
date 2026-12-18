#!/usr/bin/env node
// Kopiert die Ergebnisse eines Laufs (berlin/out/) unveraendert nach public/data/.
// Unveraendert ist Absicht: was die Seite anzeigt, ist Byte fuer Byte das, was der Lauf
// geschrieben hat - einschliesslich provenance.json mit den SHA-256-Summen.
import { cp, mkdir, readdir, rm, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';

const root = resolve(import.meta.dirname, '..');
const from = resolve(root, '..', 'out');
const to = resolve(root, 'public', 'data');

const cases = (await readdir(from, { withFileTypes: true }))
  .filter((e) => e.isDirectory() && /^uc\d+_/.test(e.name))
  .map((e) => e.name)
  .sort();

if (cases.length === 0) {
  console.error(`Keine Use-Case-Ordner in ${from}. Erst einen Lauf ausfuehren.`);
  process.exit(1);
}

await rm(to, { recursive: true, force: true });
await mkdir(to, { recursive: true });

const manifest = [];
for (const name of cases) {
  const files = (await readdir(resolve(from, name))).filter((f) => /\.(tsv|txt|json)$/.test(f)).sort();
  await cp(resolve(from, name), resolve(to, name), { recursive: true });
  manifest.push({ use_case: name, files });
  console.log(`${name}: ${files.length} Dateien`);
}

await writeFile(
  resolve(to, 'manifest.json'),
  JSON.stringify({ kopiert_am: new Date().toISOString(), faelle: manifest }, null, 2) + '\n',
  'utf8',
);
console.log(`-> ${to}`);
