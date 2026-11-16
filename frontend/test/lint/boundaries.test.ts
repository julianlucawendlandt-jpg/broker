// SB-01 to SB-06: the architecture rules of eslint.config.js, probed with small sources placed
// (virtually) in each layer, and the strict type check.
import { spawnSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { ESLint } from 'eslint';
import tseslint from 'typescript-eslint';
import { describe, expect, it } from 'vitest';

import { architecture, libraries, stateOnly } from '../../eslint.config.js';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');

const probe = new ESLint({
  cwd: ROOT,
  overrideConfigFile: true,
  overrideConfig: [
    { files: ['**/*.{ts,tsx}'], languageOptions: { parser: tseslint.parser } },
    architecture,
    stateOnly,
    ...libraries,
    { files: ['src/app/**'], rules: { 'no-restricted-imports': 'off' } },
  ],
});

/** The rule ids `code` breaks when it is the file `file`. */
async function broken(file: string, code: string): Promise<string[]> {
  const [result] = await probe.lintText(code, { filePath: path.join(ROOT, file) });
  const messages = result?.messages ?? [];
  const fatal = messages.find((m) => m.fatal);
  if (fatal) throw new Error(fatal.message);
  return messages.map((m) => m.ruleId ?? '');
}

const BOUNDARY = 'boundaries/element-types';
const LIBRARY = 'boundaries/external';

describe('SB-01 layer boundaries', () => {
  it.each([
    ['src/domain/probe.ts', "import { keys } from '../state/keys';"],
    ['src/domain/probe.ts', "import { StatusChip } from '../ui/chips';"],
    ['src/domain/probe.ts', "import { toApiError } from '../api/problem';"],
    ['src/ui/probe.ts', "import { useDatasets } from '../state/hooks';"],
    ['src/ui/probe.ts', "import { DatasetList } from '../screens/DatasetList';"],
    ['src/screens/probe.ts', "import { HttpAnalysisService } from '../api/http-service';"],
    ['src/screens/probe.ts', "import { createClient } from '../api/generated/client';"],
    ['src/screens/probe.ts', "import { TABLE_NAMES } from '../api/service';"],
    ['src/state/probe.ts', "import { createClient } from '../api/generated/client';"],
    ['src/domain/probe.ts', "import type { Health } from '../api/generated';"],
  ])('%s may not: %s', async (file, code) => {
    expect(await broken(file, code)).toContain(BOUNDARY);
  });

  it.each([
    ['src/domain/probe.ts', "import { useState } from 'react';"],
    ['src/domain/probe.ts', "import { VegaEmbed } from 'react-vega';"],
    ['src/ui/probe.ts', "import { Link } from 'react-router';"],
  ])('%s may not use the library: %s', async (file, code) => {
    expect(await broken(file, code)).toContain(LIBRARY);
  });

  it.each([
    ['src/domain/probe.ts', "import { fmtNum } from './real';"],
    ['src/domain/probe.ts', "import type { Run } from '../api/service';"],
    ['src/ui/probe.ts', "import { fmtNum } from '../domain/real';"],
    ['src/screens/probe.ts', "import { useDatasets } from '../state/hooks';"],
    ['src/screens/probe.ts', "import type { Run } from '../api/service';"],
    ['src/state/probe.ts', "import { toApiError } from '../api/problem';"],
    ['src/api/probe.ts', "import { createClient } from './generated/client';"],
    ['src/app/probe.ts', "import { HttpAnalysisService } from '../api/http-service';"],
  ])('%s may: %s', async (file, code) => {
    expect(await broken(file, code)).toEqual([]);
  });
});

describe('SB-02 the query cache and the service only through src/state', () => {
  it.each([
    ['src/screens/probe.ts', "import { useQueryClient } from '@tanstack/react-query';"],
    ['src/ui/probe.ts', "import { useQuery } from '@tanstack/react-query';"],
    ['src/screens/probe.ts', "import { useService } from '../state/context';"],
  ])('%s may not: %s', async (file, code) => {
    expect(await broken(file, code)).toContain('no-restricted-imports');
  });

  it('src/state and src/app may', async () => {
    const code = "import { useQueryClient } from '@tanstack/react-query';";
    expect(await broken('src/state/probe.ts', code)).toEqual([]);
    expect(
      await broken('src/app/probe.tsx', "import { StateProvider } from '../state/context';"),
    ).toEqual([]);
  });
});

describe('SB-04 CodeMirror and yaml each in one file', () => {
  const CONFINED = '@typescript-eslint/no-restricted-imports';
  const codemirror = "import { EditorView } from '@codemirror/view';";
  const yaml = "import { parseDocument } from 'yaml';";

  it.each([
    ['src/ui/probe.tsx', codemirror],
    ['src/screens/builder/probe.tsx', codemirror],
    ['src/domain/adapterYaml.ts', codemirror],
    ['src/domain/probe.ts', yaml],
    ['src/ui/CodeEditor.tsx', yaml],
  ])('%s may not: %s', async (file, code) => {
    expect(await broken(file, code)).toContain(CONFINED);
  });

  it('src/ui/CodeEditor.tsx may use CodeMirror, src/domain/adapterYaml.ts yaml', async () => {
    expect(await broken('src/ui/CodeEditor.tsx', codemirror)).toEqual([]);
    expect(await broken('src/domain/adapterYaml.ts', yaml)).toEqual([]);
  });

  it('the rule leaves the SB-02 restrictions in place', async () => {
    const code = "import { useQueryClient } from '@tanstack/react-query';";
    expect(await broken('src/screens/probe.ts', code)).toContain('no-restricted-imports');
  });
});

describe('SB-03 strict types, no any', () => {
  it('the project config forbids any and ignores only the generated client', async () => {
    const eslint = new ESLint({ cwd: ROOT });
    const config = (await eslint.calculateConfigForFile(path.join(ROOT, 'src/domain/real.ts'))) as {
      rules: Record<string, unknown>;
    };
    expect(config.rules['@typescript-eslint/no-explicit-any']).toEqual([2]);
    expect(await eslint.isPathIgnored(path.join(ROOT, 'src/api/generated/sdk.gen.ts'))).toBe(true);
    expect(await eslint.isPathIgnored(path.join(ROOT, 'src/api/service.ts'))).toBe(false);
  });

  it('tsc --noEmit passes with strict', () => {
    const tsc = path.join(ROOT, 'node_modules', 'typescript', 'bin', 'tsc');
    const run = spawnSync(process.execPath, [tsc, '--noEmit', '-p', ROOT], { encoding: 'utf8' });
    expect(run.stdout).toBe('');
    expect(run.status).toBe(0);
  }, 120_000);
});

describe('SB-06 discovery.ts is pure domain', () => {
  const FILE = 'src/domain/discovery.ts';

  it.each([
    "import { InfoChip } from '../ui/chips';",
    "import { useDiscovery } from '../state/builder-hooks';",
    "import { useState } from 'react';",
  ])('may not: %s', async (code) => {
    expect(await broken(FILE, code)).not.toEqual([]);
  });

  it('the real file breaks no rule', async () => {
    const code = readFileSync(path.join(ROOT, FILE), 'utf8');
    expect(await broken(FILE, code)).toEqual([]);
  });
});
