import { spawnSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { describe, expect, it } from 'vitest';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');

function check(...args: string[]) {
  return spawnSync(process.execPath, [path.join(ROOT, 'scripts', 'api-check.mjs'), ...args], {
    cwd: ROOT,
    encoding: 'utf8',
  });
}

// Each check runs the generator (several seconds, more under a parallel test run).
const GENERATOR_MS = 60_000;

describe('CL-01 api:check', () => {
  it(
    'passes on the committed contract and client',
    () => {
      const run = check();
      expect(run.stderr).toBe('');
      expect(run.status).toBe(0);
    },
    GENERATOR_MS,
  );

  it(
    'fails when one field of openapi.json changes',
    () => {
      const contract = JSON.parse(readFileSync(path.join(ROOT, 'openapi.json'), 'utf8')) as {
        components: { schemas: { Health: { properties: Record<string, unknown> } } };
      };
      contract.components.schemas.Health.properties.uptime = { type: 'number', title: 'Uptime' };
      const dir = mkdtempSync(path.join(tmpdir(), 'cl01-'));
      try {
        const changed = path.join(dir, 'changed.json');
        writeFileSync(changed, JSON.stringify(contract, null, 2));
        const run = check('--input', changed);
        expect(run.status).toBe(1);
        expect(run.stderr).toContain('differs: types.gen.ts');
      } finally {
        rmSync(dir, { recursive: true, force: true });
      }
    },
    GENERATOR_MS,
  );
});
