// Adapter versions X.Y.Z (builder spec 5.2).
export type Version = [major: number, minor: number, patch: number];

const VERSION = /^(\d+)\.(\d+)\.(\d+)$/;

export function parseVersion(text: string): Version | null {
  const m = VERSION.exec(text);
  return m === null ? null : [Number(m[1]), Number(m[2]), Number(m[3])];
}

function compareParsed(x: Version, y: Version): number {
  return x[0] - y[0] || x[1] - y[1] || x[2] - y[2];
}

/** Negative, 0 or positive, by number (1.10.0 is above 1.9.0); unreadable versions sort first. */
export function compareVersions(a: string, b: string): number {
  const [x, y] = [parseVersion(a), parseVersion(b)];
  if (x === null || y === null) return Number(x !== null) - Number(y !== null);
  return compareParsed(x, y);
}

/** The highest version with its patch raised by one; 1.0.0 when there is none. */
export function nextPatch(versions: readonly string[]): string {
  const parsed = versions.map(parseVersion).filter((v): v is Version => v !== null);
  if (parsed.length === 0) return '1.0.0';
  const [major, minor, patch] = parsed.reduce((a, b) => (compareParsed(b, a) > 0 ? b : a));
  return `${major}.${minor}.${patch + 1}`;
}
