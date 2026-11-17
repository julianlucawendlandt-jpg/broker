import { readFileSync } from 'node:fs';

import { describe, expect, it } from 'vitest';

import type { Verdict, VerdictLabel } from '../../src/api/service';
import {
  countByLabel,
  evidenceRows,
  IMPRECISE_RECOVERY_TEXT,
  isImpreciseRecovery,
  LABEL_ORDER,
  LABEL_TEXT,
  labelText,
  labelTone,
  MODIFIER_TEXT,
  modifierText,
  REASON_TEXT,
  reasonText,
  sortVerdicts,
  verdictText,
  verdictTone,
} from '../../src/domain/verdicts';
import { tiny } from '../tiny-ribo';

function verdict(hypothesis: string, label: VerdictLabel, p: number | null): Verdict {
  return {
    spec_id: 's',
    hypothesis,
    label,
    reason: null,
    modifiers: [],
    evidence: { g_rw: 0.1, ci_rw: null, p, power: null, power_source: 'NONE', beta: null },
  };
}

function enumOf(schema: string): string[] {
  const contract = JSON.parse(
    readFileSync(new URL('../../openapi.json', import.meta.url), 'utf8'),
  ) as {
    components: { schemas: Record<string, { enum: string[] }> };
  };
  const found = contract.components.schemas[schema];
  if (found === undefined) throw new Error(`openapi.json has no schema ${schema}`);
  return found.enum;
}

describe('verdicts', () => {
  it('VD-01 sortVerdicts: label order, then p, then name', () => {
    const list = [
      verdict('Z', 'NOT_EVALUATED', null),
      verdict('B', 'UNDERPOWERED', 0.5),
      verdict('A', 'UNDERPOWERED', 0.5),
      verdict('C', 'UNDERPOWERED', 0.1),
      verdict('D', 'RECOVERABLE', 0.01),
      verdict('E', 'NON_IDENTIFIABLE', null),
      verdict('F', 'ABSENT_AT_ADEQUATE_POWER', 0.7),
      verdict('G', 'UNDERPOWERED', null),
    ];
    expect(sortVerdicts(list).map((v) => v.hypothesis)).toEqual([
      'D',
      'F',
      'C',
      'A',
      'B',
      'G',
      'E',
      'Z',
    ]);
    expect(list[0]?.hypothesis).toBe('Z'); // not sorted in place
  });

  it('VD-02 countByLabel of nothing has every label at 0', () => {
    expect(countByLabel([])).toEqual(Object.fromEntries(LABEL_ORDER.map((l) => [l, 0])));
    expect(countByLabel(tiny.verdicts).UNDERPOWERED).toBe(2);
  });

  it('VD-03 every code of the OpenAPI enums has a text', () => {
    expect(Object.keys(LABEL_TEXT).sort()).toEqual(enumOf('VerdictLabel').sort());
    expect(Object.keys(MODIFIER_TEXT).sort()).toEqual(enumOf('Modifier').sort());
    expect(Object.keys(REASON_TEXT).sort()).toEqual(enumOf('SkipReason').sort());
    expect([...LABEL_ORDER].sort()).toEqual(enumOf('VerdictLabel').sort());
  });

  it('an unknown code renders as itself', () => {
    expect(labelText('RECOVERABLE')).toBe(LABEL_TEXT.RECOVERABLE);
    expect(modifierText('POWER_UNKNOWN')).toBe(MODIFIER_TEXT.POWER_UNKNOWN);
    expect(reasonText('NO_PLANT')).toBe(REASON_TEXT.NO_PLANT);
    expect(reasonText('ValueError: broken')).toBe('ValueError: broken');
    expect(labelText('toString')).toBe('toString');
  });

  it('labelTone', () => {
    expect(LABEL_ORDER.map(labelTone)).toEqual(['good', 'neutral', 'warning', 'critical', 'muted']);
  });

  it('an imprecise recovery warns and says why; other verdicts keep their label', () => {
    const imprecise = {
      ...verdict('P', 'RECOVERABLE', 0.01),
      modifiers: ['TRANSFER_IMPRECISE' as const],
    };
    expect(isImpreciseRecovery(imprecise)).toBe(true);
    expect(verdictTone(imprecise)).toBe('warning');
    expect(verdictText(imprecise)).toBe(IMPRECISE_RECOVERY_TEXT);

    const clean = verdict('Q', 'RECOVERABLE', 0.01);
    expect(verdictTone(clean)).toBe('good');
    expect(verdictText(clean)).toBe(LABEL_TEXT.RECOVERABLE);

    // the modifier only changes a RECOVERABLE verdict
    const under = {
      ...verdict('R', 'UNDERPOWERED', 0.3),
      modifiers: ['TRANSFER_IMPRECISE' as const],
    };
    expect(isImpreciseRecovery(under)).toBe(false);
    expect(verdictTone(under)).toBe('warning');
    expect(verdictText(under)).toBe(LABEL_TEXT.UNDERPOWERED);
  });

  it('VD-04 evidenceRows omits null fields and formats the CI', () => {
    const [aug] = tiny.verdicts;
    if (aug === undefined) throw new Error('no verdict');
    expect(evidenceRows(aug)).toEqual([
      { label: 'Effect g_rw', value: '0.0311 [0.00414, 0.0527]' },
      { label: 'p', value: '0.50' },
      { label: 'Power', value: '0 (SIMULATION)' },
      { label: 'Dispersion beta', value: '48.8' },
    ]);
    expect(evidenceRows(verdict('X', 'NOT_EVALUATED', null))).toEqual([
      { label: 'Effect g_rw', value: '0.100' },
    ]);
  });
});
