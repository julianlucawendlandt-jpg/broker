import { describe, expect, it } from 'vitest';

import { fmtCI, fmtNum, fmtP, parseCell, parseNumber, toNumber } from '../../src/domain/real';

describe('real', () => {
  it('RE-01 toNumber', () => {
    expect(toNumber(0.5)).toBe(0.5);
    expect(toNumber('Infinity')).toBe(Infinity);
    expect(toNumber('-Infinity')).toBe(-Infinity);
    expect(toNumber('NaN')).toBeNaN();
    expect(toNumber(null)).toBeNull();
  });

  it('RE-02 parseCell', () => {
    expect(parseCell('')).toBeNull();
    expect(parseCell('TRUE')).toBe(true);
    expect(parseCell('FALSE')).toBe(false);
    expect(parseCell('inf')).toBe(Infinity);
    expect(parseCell('-inf')).toBe(-Infinity);
    expect(parseCell('nan')).toBeNaN();
    expect(parseCell('0.25')).toBe(0.25);
    expect(parseCell('1e-05')).toBe(1e-5);
    expect(parseCell('AUG')).toBe('AUG');
    expect(parseCell('12abc')).toBe('12abc');
    expect(parseCell('start;m3')).toBe('start;m3');
  });

  it('parseNumber reads decimal text only', () => {
    expect(parseNumber('-3')).toBe(-3);
    expect(parseNumber('.5')).toBe(0.5);
    expect(parseNumber('0x10')).toBeNull();
    expect(parseNumber(' 1')).toBeNull();
    expect(parseNumber('Infinity')).toBeNull();
  });

  it('RE-03 fmtNum and fmtP', () => {
    expect(fmtNum(0.123456)).toBe('0.123');
    expect(fmtNum(12345)).toBe('1.23e+4');
    expect(fmtNum(0.0001234)).toBe('1.23e-4');
    expect(fmtNum(0.1)).toBe('0.100');
    expect(fmtNum(Infinity)).toBe('∞');
    expect(fmtNum(null)).toBe('—');
    expect(fmtP(0.25, 3)).toBe('≤ 0.25');
    expect(fmtP(0.5, 3)).toBe('0.50');
  });

  it('fmtNum edge cases', () => {
    expect(fmtNum(-Infinity)).toBe('−∞');
    expect(fmtNum(NaN)).toBe('NaN');
    expect(fmtNum(0)).toBe('0');
    expect(fmtNum(18)).toBe('18');
    expect(fmtNum(1234.5)).toBe('1230');
    expect(fmtNum(-0.5)).toBe('-0.500');
    expect(fmtP(null, 3)).toBe('—');
    expect(fmtP(0.25)).toBe('0.25');
  });

  it('fmtCI', () => {
    expect(fmtCI(0.1, 0.25)).toBe('[0.100, 0.250]');
    expect(fmtCI(null, 1)).toBe('—');
    expect(fmtCI(1, null)).toBe('—');
  });
});
