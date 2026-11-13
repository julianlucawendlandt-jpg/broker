// The files of a chosen folder as the upload sends them (spec 7.3).
export const MANIFEST = 'manifest.toml';

function segments(path: string): string[] {
  return path
    .replaceAll('\\', '/')
    .split('/')
    .filter((s) => s !== '');
}

/**
 * Paths relative to the chosen folder, "/"-separated. A folder picker and a dropped folder
 * both name the folder itself first ("tiny/manifest.toml"); that common first segment is
 * removed when every path has it and lies below it.
 */
export function relativeToFolder(paths: readonly string[]): string[] {
  const split = paths.map(segments);
  const first = split[0]?.[0];
  const common = first !== undefined && split.every((s) => s.length > 1 && s[0] === first);
  return split.map((s) => (common ? s.slice(1) : s).join('/'));
}

/** Whether the folder (paths relative to it) has a manifest at its root. */
export function hasRootManifest(relativePaths: readonly string[]): boolean {
  return relativePaths.includes(MANIFEST);
}
