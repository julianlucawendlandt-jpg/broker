import { describe, expect, it } from 'vitest';

import { hasRootManifest, relativeToFolder } from '../../src/domain/upload';

describe('upload paths', () => {
  it('drops the chosen folder from picker and drop paths', () => {
    expect(relativeToFolder(['tiny/manifest.toml', 'tiny/counts/r1.tsv'])).toEqual([
      'manifest.toml',
      'counts/r1.tsv',
    ]);
    expect(relativeToFolder(['/tiny/manifest.toml', '\\tiny\\counts\\r1.tsv'])).toEqual([
      'manifest.toml',
      'counts/r1.tsv',
    ]);
  });

  it('keeps paths without one common folder', () => {
    expect(relativeToFolder(['manifest.toml', 'counts/r1.tsv'])).toEqual([
      'manifest.toml',
      'counts/r1.tsv',
    ]);
    expect(relativeToFolder(['a/x.tsv', 'b/y.tsv'])).toEqual(['a/x.tsv', 'b/y.tsv']);
    expect(relativeToFolder([])).toEqual([]);
  });

  it('needs manifest.toml at the root', () => {
    expect(hasRootManifest(['manifest.toml', 'counts/r1.tsv'])).toBe(true);
    expect(hasRootManifest(['sub/manifest.toml'])).toBe(false);
  });
});
