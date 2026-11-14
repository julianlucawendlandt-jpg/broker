import { describe, expect, it } from 'vitest';

import { folderFiles, hasRootManifest, relativeToFolder } from '../../src/domain/upload';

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

  it('folderFiles: paths relative to the folder, or null without a root manifest', () => {
    const file = new Blob(['x']);
    expect(
      folderFiles([
        { path: 'tiny/manifest.toml', file },
        { path: 'tiny/r1.csv', file },
      ]),
    ).toEqual([
      { path: 'manifest.toml', file },
      { path: 'r1.csv', file },
    ]);
    expect(folderFiles([{ path: 'tiny/sub/manifest.toml', file }])).toBeNull();
  });
});
