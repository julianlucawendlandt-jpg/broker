// The files of a chosen folder as the upload sends them (spec 7.3, builder spec 7.5).
import type { UploadFile } from '../api/service';

export const MANIFEST = 'manifest.toml';
export const NO_MANIFEST = `The folder has no ${MANIFEST} at its root.`;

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

/** The chosen files with paths relative to their folder; null when it has no root manifest. */
export function folderFiles(chosen: readonly UploadFile[]): UploadFile[] | null {
  const paths = relativeToFolder(chosen.map((c) => c.path));
  if (!hasRootManifest(paths)) return null;
  return chosen.map((c, i) => ({ path: paths[i] ?? c.path, file: c.file }));
}
