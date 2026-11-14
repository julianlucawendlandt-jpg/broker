// SB-05 (builder spec 3): the production build's entry chunk holds no CodeMirror module and no
// builder screen; both arrive with the lazily loaded builder routes.
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { build, type Rollup } from 'vite';
import { expect, it } from 'vitest';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');

it('SB-05 the entry chunk has no @codemirror and no src/screens/builder module', async () => {
  const result = await build({
    root: ROOT,
    configFile: path.join(ROOT, 'vite.config.ts'),
    logLevel: 'silent',
    build: { write: false },
  });
  const outputs = (Array.isArray(result) ? result : [result]) as Rollup.RollupOutput[];
  const chunks = outputs
    .flatMap((o) => o.output)
    .filter((c): c is Rollup.OutputChunk => c.type === 'chunk');
  const entry = chunks.find((c) => c.isEntry);
  if (entry === undefined) throw new Error('the build has no entry chunk');
  const modules = Object.keys(entry.modules).map((m) => m.replaceAll('\\', '/'));

  expect(modules.some((m) => m.includes('/src/screens/DatasetList.tsx'))).toBe(true);
  expect(modules.filter((m) => m.includes('@codemirror/'))).toEqual([]);
  expect(modules.filter((m) => m.includes('/src/screens/builder/'))).toEqual([]);
  // ... and the lazy chunks do have them.
  const lazy = chunks.filter((c) => !c.isEntry).flatMap((c) => Object.keys(c.modules));
  expect(lazy.some((m) => m.includes('@codemirror/view'))).toBe(true);
}, 300_000);
