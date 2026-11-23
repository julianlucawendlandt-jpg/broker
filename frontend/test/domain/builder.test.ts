// The adapter builder's domain units (builder spec 9.2): DR, SV, YA, JP, VA, PV and BF.
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { describe, expect, it } from 'vitest';

import { ApiError, type DraftInfo, type JobEvent } from '../../src/api/service';
import { findDefinition, outline, starlarkDefs } from '../../src/domain/adapterYaml';
import {
  ADAPTER_NAME_RULE,
  adapterNameError,
  fileGroups,
  isEditable,
  isStale,
  logicPath,
  publishState,
} from '../../src/domain/drafts';
import {
  bufferReducer,
  bufferStatus,
  EMPTY_BUFFER,
  needsSave,
  type BufferEvent,
} from '../../src/domain/editorBuffer';
import {
  applyJobEvent,
  beforeJobEvents,
  isJobTerminal,
  stagesOfReport,
  type JobProgress,
} from '../../src/domain/jobProgress';
import { distributionFacts, previewColumns, previewRecords } from '../../src/domain/preview';
import { compareVersions, nextPatch, parseVersion } from '../../src/domain/semver';
import {
  checkRecords,
  featureRecords,
  HINTED_CODES,
  problemHint,
  summaryFacts,
  warningText,
} from '../../src/domain/validation';
import { builder, crashedLog } from '../tiny-builder';
import { copy } from '../tiny-ribo';

const SPEC = builder.files['adapter.yaml'] ?? '';
const STAR = builder.files['logic/features.star'] ?? '';
const fold = (events: readonly JobEvent[]) => events.reduce(applyJobEvent, beforeJobEvents());
const statuses = (p: JobProgress) => p.stages.map((s) => s.status);

/** The 1-based line of the first line of `text` that equals `line`. */
function lineOf(text: string, line: string): number {
  const index = text.split('\n').indexOf(line);
  if (index < 0) throw new Error(`no line ${JSON.stringify(line)}`);
  return index + 1;
}

describe('drafts', () => {
  it('DR-01 isEditable and fileGroups', () => {
    const files = [
      { path: 'adapter.yaml', size: 10 },
      { path: 'logic/z.star', size: 2 },
      { path: 'logic/a.star', size: 3 },
      ...['manifest.toml', 'r1.csv', 'r2.csv', 'sub/r3.csv'].map((f) => ({
        path: `fixture/${f}`,
        size: 100,
      })),
      { path: 'DEFINITION_HASH', size: 64 },
    ];
    expect(files.map((f) => isEditable(f.path))).toEqual([
      true,
      true,
      true,
      false,
      false,
      false,
      false,
      false,
    ]);
    expect(isEditable('logic/sub/a.star')).toBe(false);
    expect(fileGroups(files)).toEqual({
      definition: files[0],
      logic: [files[2], files[1]],
      fixture: { count: 4, bytes: 400 },
      other: [files[7]],
    });
    expect(fileGroups([]).definition).toBeNull();
  });

  it('DR-02 logicPath', () => {
    expect(logicPath('features')).toBe('logic/features.star');
    expect(logicPath('_helpers2')).toBe('logic/_helpers2.star');
    for (const bad of ['Features', 'a-b', '../x', '']) {
      expect(logicPath(bad)).toEqual({ error: 'Use lower-case letters, digits and _' });
    }
  });

  it('adapterNameError follows the server rule and refuses the reserved name new', () => {
    for (const good of ['ab', 'mpra_stored2', `a${'b'.repeat(40)}`]) {
      expect(adapterNameError(good)).toBeNull();
    }
    for (const bad of ['a', '2ab', 'Ab', 'a-b', `a${'b'.repeat(41)}`]) {
      expect(adapterNameError(bad)).toBe(ADAPTER_NAME_RULE);
    }
    expect(adapterNameError('new')).toBe("'new' is reserved");
  });

  it('DR-03 publishState gives each state; isStale compares hashes', () => {
    const draft = (changes: Partial<DraftInfo>): DraftInfo => ({
      ...copy(builder.draftValidated),
      ...changes,
    });
    const last = builder.draftValidated.last_validation;
    expect(publishState(draft({}))).toBe('READY');
    expect(publishState(draft({ last_validation: null }))).toBe('NEVER_VALIDATED');
    expect(publishState(draft({ content_hash: 'changed' }))).toBe('STALE');
    expect(publishState(draft({ last_validation: last && { ...last, ok: false } }))).toBe('FAILED');
    expect(publishState(draft({ problems: builder.draftNew.problems }))).toBe('HAS_PROBLEMS');
    expect(isStale(builder.reportPassed, draft({}))).toBe(false);
    expect(isStale(builder.reportPassed, draft({ content_hash: 'changed' }))).toBe(true);
  });
});

describe('semver', () => {
  it('SV-01 parseVersion, compareVersions, nextPatch', () => {
    expect(parseVersion('1.10.0')).toEqual([1, 10, 0]);
    for (const bad of ['1.0', '1.0.0-rc1', 'v1.0.0', '']) expect(parseVersion(bad)).toBeNull();
    expect(compareVersions('1.10.0', '1.9.0')).toBeGreaterThan(0);
    expect(compareVersions('1.9.0', '1.10.0')).toBeLessThan(0);
    expect(compareVersions('2.0.0', '2.0.0')).toBe(0);
    expect(compareVersions('x', '0.0.1')).toBeLessThan(0);
    expect(compareVersions('0.0.1', 'x')).toBeGreaterThan(0);
    expect(nextPatch([])).toBe('1.0.0');
    expect(nextPatch(['1.2.3', '1.10.0'])).toBe('1.10.1');
    expect(nextPatch(['1.2.3', 'draft'])).toBe('1.2.4');
  });
});

describe('adapterYaml', () => {
  it('YA-01 outline of the stored MPRA adapter.yaml', () => {
    const o = outline(SPEC);
    const at = (names: string[], line: (n: string) => string) =>
      names.map((name) => ({ name, line: lineOf(SPEC, line(name)) }));
    const params = ['fraction_map', 'min_reads', 'max_units', 'n_groups', 'nt_window', 'structure'];
    expect(o.params).toEqual(at(params, (n) => `  ${n}:`));
    const features = ['fraction', 'uaug', 'uorf', 'uaug_oof', 'uaug_if', 'shuffled', 'kozak'];
    expect(o.features).toEqual(at([...features, 'nt', 'gc', 'mfe'], (n) => `  - name: ${n}`));
    expect(o.catalog.map((c) => c.name)).toEqual([
      'UAUG',
      'UORF',
      'UAUG_OOF',
      'UAUG_IF',
      'KOZAK',
      'NT',
      'GC',
      'STRUCTURE',
      'SHUFFLED',
    ]);
    expect(o.catalog[0]?.line).toBe(
      lineOf(SPEC, '  - {name: UAUG, components: [uaug], plant: {trend: {}},'),
    );
    const functions = ['uaug', 'uorf', 'uaug_oof', 'uaug_if', 'gc_content', 'mfe'];
    const sourceOf = (fn: string) => `    source: {starlark: {function: ${fn}, input: unit}}`;
    expect(o.functions).toEqual(at(functions, sourceOf));
    expect(o.error).toBeNull();
  });

  it('YA-02 a YAML error lists what comes before it; no truncation throws', () => {
    const lines = SPEC.split('\n');
    expect(lines[11]).toBe('    type: list_list_int');
    lines[11] = '    type: a: b';
    const o = outline(lines.join('\n'));
    expect(o.error?.line).toBe(12);
    expect(o.params).toEqual([{ name: 'fraction_map', line: 11 }]);
    expect([o.features, o.catalog, o.functions]).toEqual([[], [], []]);
    for (let k = 0; k < 50; k += 1) {
      const cut = outline(SPEC.slice(0, Math.floor((SPEC.length * k) / 50)));
      expect(cut.params.length).toBeLessThanOrEqual(6);
    }
  });

  it('YA-03 starlarkDefs finds top-level defs; findDefinition the file and line', () => {
    expect(starlarkDefs(STAR).map((d) => d.name)).toEqual([
      'orf_classes',
      'uaug',
      'uorf',
      'uaug_oof',
      'uaug_if',
      'gc_content',
      'mfe',
    ]);
    expect(starlarkDefs('def outer(x):\n    def inner(y):\n        return y\n')).toEqual([
      { name: 'outer', line: 1 },
    ]);
    const files = [
      { path: 'logic/a.star', text: 'x = 1\n' },
      { path: 'logic/features.star', text: STAR },
    ];
    expect(findDefinition('gc_content', files)).toEqual({
      path: 'logic/features.star',
      line: lineOf(STAR, 'def gc_content(unit):'),
    });
    expect(findDefinition('nope', files)).toBeNull();
  });
});

describe('jobProgress', () => {
  it('JP-01 a passing log folds to four OK stages, eight passed checks, SUCCEEDED', () => {
    const p = fold(builder.jobPassed);
    expect(p.status).toBe('SUCCEEDED');
    expect(statuses(p)).toEqual(['OK', 'OK', 'OK', 'OK']);
    expect(p.stages.map((s) => s.durationMs)).toEqual(
      builder.reportPassed.stages.map((s) => s.duration_ms),
    );
    expect(p.checks).toHaveLength(8);
    expect(p.checks.every((c) => c.passed)).toBe(true);
    expect([p.error, isJobTerminal(p.status)]).toEqual([null, true]);
  });

  it('JP-02 a failed build; a crashed job keeps its job.error Problem', () => {
    const failed = fold(builder.jobFailed);
    expect(statuses(failed)).toEqual(['OK', 'OK', 'FAILED', 'SKIPPED']);
    expect(stagesOfReport(builder.reportFailed)).toEqual(failed.stages);

    const log = crashedLog('LIMIT_EXCEEDED');
    const crashed = fold(log);
    expect(crashed.status).toBe('FAILED');
    expect(statuses(crashed)).toEqual(['OK', 'OK', 'FAILED', 'WAITING']);
    expect(crashed.error).toEqual(log.find((e) => e.type === 'job.error')?.data);
    const report = { ...builder.reportFailed, stages: [] };
    expect(statuses({ ...crashed, stages: stagesOfReport(report) })).toEqual([
      'SKIPPED',
      'SKIPPED',
      'SKIPPED',
      'SKIPPED',
    ]);
  });

  it('JP-03 while a stage is unfinished exactly one runs; the input is never changed', () => {
    let p = beforeJobEvents();
    expect(statuses(p)).toEqual(['WAITING', 'WAITING', 'WAITING', 'WAITING']);
    for (const e of builder.jobPassed) {
      const before = JSON.stringify(p);
      const next = applyJobEvent(p, e);
      expect(JSON.stringify(p)).toBe(before);
      p = next;
      const unfinished = p.stages.some((s) => s.status === 'WAITING' || s.status === 'RUNNING');
      if (p.status === 'RUNNING' && unfinished) {
        expect(p.stages.filter((s) => s.status === 'RUNNING')).toHaveLength(1);
      }
    }
    const unknown: JobEvent = {
      id: 99,
      type: 'stage.finished',
      // An event a newer server might send; the fold ignores it.
      data: { stage: 'publish', status: 'OK', duration_ms: 1 },
    };
    expect(applyJobEvent(p, unknown)).toBe(p);
    const running = fold(builder.jobPassed.slice(0, 2));
    const cancelled = applyJobEvent(running, {
      id: 3,
      type: 'job.status',
      data: { status: 'CANCELLED' },
    });
    expect(statuses(cancelled)).toEqual(['OK', 'SKIPPED', 'WAITING', 'WAITING']);
  });
});

describe('validation', () => {
  const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
  const schemas = (
    JSON.parse(readFileSync(path.join(ROOT, 'openapi.json'), 'utf8')) as {
      components: { schemas: Record<string, { properties: { code: { enum: string[] } } }> };
    }
  ).components.schemas;
  const enumOf = (schema: string) => schemas[schema]?.properties.code.enum ?? [];

  it('VA-01 every warning code has a sentence; every builder problem code has a hint', () => {
    const warnings = enumOf('Warning');
    expect(warnings).toHaveLength(9);
    for (const code of warnings) {
      expect(warningText(code as Parameters<typeof warningText>[0])).toMatch(/^[A-Z].+\.$/);
    }
    // The codes of version 0.1 have no hint; any other code of the contract must have one.
    const before = [
      'MANIFEST_INVALID',
      'READER_ERROR',
      'CONTRACT_VIOLATION',
      'UNKNOWN_ADAPTER',
      'INVALID_DATASET',
      'INVALID_SPEC',
      'REQUEST_INVALID',
      'UPLOAD_INVALID',
      'UPLOAD_TOO_LARGE',
      'NOT_FOUND',
      'RUN_NOT_FINISHED',
      'CONFLICT',
      'LOCAL_PATHS_DISABLED',
      'INTERNAL',
    ];
    // The Plan page shows a PLAN_INVALID line under the field it names (planning frontend spec 4).
    const placed = ['PLAN_INVALID'];
    expect(new Set(enumOf('Problem'))).toEqual(new Set([...before, ...placed, ...HINTED_CODES]));
    for (const code of HINTED_CODES) expect(problemHint(code)).toMatch(/^[A-Z].+\.$/);
    expect(problemHint('NOT_FOUND')).toBeNull();
    expect(problemHint('NETWORK')).toBeNull();
  });

  it('report rows: summary facts, features and the sorted conformance checks', () => {
    const summary = builder.reportPassed.dataset;
    if (summary === null) throw new Error('the passing report has no dataset');
    expect(summaryFacts(summary)).toEqual([
      { label: 'Units', value: '8' },
      { label: 'Positions', value: '3' },
      { label: 'Replicates', value: 'R1, R2' },
      { label: 'Channels', value: 'main' },
    ]);
    expect(featureRecords(summary)[6]).toEqual({
      name: 'kozak',
      role: 'hypothesis',
      kind: 'MULTI_CATEGORICAL',
      n_columns: 60,
      dropped: '',
    });
    const shuffled = {
      ...builder.reportPassed,
      conformance: [...builder.reportPassed.conformance].reverse(),
    };
    expect(checkRecords(shuffled).map((r) => r.check)).toEqual(
      builder.reportPassed.conformance.map((c) => c.check),
    );
    expect(checkRecords(builder.reportPassed)[0]).toEqual({
      check: 'CF-01',
      passed: true,
      detail: '',
    });
  });
});

describe('preview', () => {
  it('PV-01 columns and records of the fixture preview; lists and objects as JSON', () => {
    expect(previewColumns(builder.preview)).toEqual(['id', 'seq', 'value']);
    const [first] = builder.preview.units;
    expect(previewRecords(builder.preview)[0]).toEqual({
      id: first?.id,
      seq: first?.fields.seq,
      value: first?.value,
    });
    const nested = {
      ...builder.preview,
      units: [
        { id: 'u1', fields: { seq: 'ATG', pos: [1, 2], meta: { a: 1 } }, value: [0.5, null] },
      ],
    };
    expect(previewColumns(nested)).toEqual(['id', 'seq', 'pos', 'meta', 'value']);
    expect(previewRecords(nested)).toEqual([
      { id: 'u1', seq: 'ATG', pos: '[1,2]', meta: '{"a":1}', value: '[0.5,null]' },
    ]);
  });

  it('distributionFacts: levels for a categorical feature, mean and SD for a continuous one', () => {
    expect(distributionFacts(builder.preview)).toEqual([
      { label: 'Units', value: '8' },
      { label: 'Missing', value: '0' },
      { label: 'Levels used', value: '2' },
    ]);
    const continuous = {
      ...builder.preview,
      distribution: { n_units: 8, n_missing: 1, levels_used: null, mean: 0.5, sd: 'NaN' as const },
    };
    expect(
      distributionFacts(continuous)
        .slice(2)
        .map((f) => f.label),
    ).toEqual(['Mean', 'SD']);
  });
});

describe('editorBuffer', () => {
  it('BF-01 an edit during a save stays unsaved; a failed save keeps the text', () => {
    const run = (events: BufferEvent[], from = EMPTY_BUFFER) => events.reduce(bufferReducer, from);
    expect(bufferStatus(EMPTY_BUFFER)).toBe('LOADING');
    expect(needsSave(EMPTY_BUFFER)).toBe(false);
    const saving = run([
      { type: 'LOADED', text: 'a' },
      { type: 'EDIT', text: 'ab' },
      { type: 'SAVE_STARTED' },
    ]);
    expect([bufferStatus(saving), saving.inflight, needsSave(saving)]).toEqual([
      'SAVING',
      'ab',
      false,
    ]);
    const b = run([
      { type: 'LOADED', text: 'a' },
      { type: 'EDIT', text: 'ab' },
      { type: 'SAVE_STARTED' },
      { type: 'EDIT', text: 'abc' },
      { type: 'SAVE_OK', sent: 'ab' },
    ]);
    expect([bufferStatus(b), needsSave(b), b.saved, b.text]).toEqual([
      'UNSAVED',
      true,
      'ab',
      'abc',
    ]);

    const error = new ApiError({ status: 0, code: 'NETWORK', title: 'Service not reachable' });
    const after = run([{ type: 'SAVE_STARTED' }, { type: 'SAVE_FAILED', error }], b);
    expect([bufferStatus(after), after.text, after.error, needsSave(after)]).toEqual([
      'ERROR',
      'abc',
      error,
      true,
    ]);
    const reverted = bufferReducer(after, { type: 'EDIT', text: 'ab' });
    expect(bufferStatus(reverted)).toBe('SAVED');
    const saved = bufferReducer(after, { type: 'SAVE_OK', sent: 'abc' });
    expect([bufferStatus(saved), saved.error]).toEqual(['SAVED', null]);
  });
});
