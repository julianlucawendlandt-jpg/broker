import { describe, expect, it } from 'vitest';

import { ApiError, isCode, toApiError } from '../../src/api/problem';
import { tiny } from '../tiny-ribo';

describe('CL-02 toApiError', () => {
  it('copies a Problem body', () => {
    const e = toApiError(tiny.problemManifestInvalid, 422);
    expect(e).toBeInstanceOf(ApiError);
    expect([e.status, e.code, e.title, e.detail]).toEqual([
      422,
      'MANIFEST_INVALID',
      'Invalid manifest',
      "unknown adapter 'rna' (known: mpra_polysome, ribo, workflow_runs)",
    ]);
    expect(e.problems).toEqual([
      "unknown adapter 'rna' (known: mpra_polysome, ribo, workflow_runs)",
    ]);
  });

  it('a Problem without problems has none', () => {
    const { problems: _, ...bare } = tiny.problemManifestInvalid;
    expect(toApiError(bare).problems).toEqual([]);
  });

  it('a fetch TypeError is NETWORK with status 0', () => {
    const e = toApiError(new TypeError('Failed to fetch'));
    expect([e.status, e.code]).toEqual([0, 'NETWORK']);
  });

  it('a non-JSON body is HTTP_<status>, detail cut to 200 characters', () => {
    const html = `<html>${'x'.repeat(500)}</html>`;
    const e = toApiError(html, 502);
    expect([e.status, e.code]).toEqual([502, 'HTTP_502']);
    expect(e.detail).toBe(html.slice(0, 200));
    expect(toApiError({ unexpected: true }, 500).detail).toBe('{"unexpected":true}');
  });

  it('an ApiError is itself', () => {
    const e = new ApiError({ status: 409, code: 'CONFLICT', title: 'Conflict' });
    expect(toApiError(e)).toBe(e);
    expect(e.detail).toBeNull();
    expect(e.message).toBe('Conflict');
  });

  it('anything else without a status is UNEXPECTED', () => {
    expect(toApiError(new SyntaxError('bad JSON'))).toMatchObject({
      status: 0,
      code: 'UNEXPECTED',
      detail: 'SyntaxError: bad JSON',
    });
    expect(toApiError('odd').detail).toBe('odd');
  });

  it('isCode', () => {
    const e = toApiError(tiny.problemManifestInvalid);
    expect(isCode(e, 'MANIFEST_INVALID')).toBe(true);
    expect(isCode(e, 'CONFLICT')).toBe(false);
    expect(isCode(new Error('x'), 'MANIFEST_INVALID')).toBe(false);
  });
});
