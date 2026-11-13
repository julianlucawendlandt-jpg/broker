// npm run api:check (CL-01): regenerate the client with the api:gen command into a temporary
// folder and fail if it differs from the committed src/api/generated.
//
//   node scripts/api-check.mjs [--input FILE]   (--input: check another contract file)
import { spawnSync } from 'node:child_process';
import { copyFileSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const GENERATED = path.join(ROOT, 'src', 'api', 'generated');
const CLI = path.join(ROOT, 'node_modules', '@hey-api', 'openapi-ts', 'bin', 'run.js');

/**
 * The api:gen command's arguments with the output replaced, and its input file name. The
 * input stays as api:gen gives it: the generator writes that name into the client.
 */
function generateArgs(output) {
  const pkg = JSON.parse(readFileSync(path.join(ROOT, 'package.json'), 'utf8'));
  const [command, ...args] = pkg.scripts['api:gen'].split(/\s+/);
  if (command !== 'openapi-ts') throw new Error(`api:gen does not run openapi-ts: ${command}`);
  const at = (flag) => {
    const i = args.indexOf(flag);
    if (i < 0) throw new Error(`api:gen has no ${flag}`);
    return i + 1;
  };
  args[at('-o')] = output;
  return { args, input: args[at('-i')] };
}

/** Relative path -> text (line ends normalised, so a CRLF checkout compares equal). */
function readTree(dir) {
  return new Map(
    readdirSync(dir, { recursive: true, withFileTypes: true })
      .filter((entry) => entry.isFile())
      .map((entry) => {
        const file = path.join(entry.parentPath, entry.name);
        const text = readFileSync(file, 'utf8').replaceAll('\r\n', '\n');
        return [path.relative(dir, file).replaceAll('\\', '/'), text];
      }),
  );
}

function differences(expected, actual) {
  const names = new Set([...expected.keys(), ...actual.keys()]);
  return [...names].sort().flatMap((name) => {
    if (!actual.has(name)) return [`missing from src/api/generated: ${name}`];
    if (!expected.has(name)) return [`not generated any more: ${name}`];
    return expected.get(name) === actual.get(name) ? [] : [`differs: ${name}`];
  });
}

function main() {
  const temp = mkdtempSync(path.join(tmpdir(), 'api-check-'));
  try {
    const output = path.join(temp, 'generated');
    const { args, input } = generateArgs(output);
    // With --input, the other file is checked under api:gen's input name, in a folder of its own.
    const at = process.argv.indexOf('--input');
    let cwd = ROOT;
    if (at >= 0) {
      cwd = path.join(temp, 'contract');
      mkdirSync(cwd);
      copyFileSync(path.resolve(process.argv[at + 1]), path.join(cwd, input));
    }
    const run = spawnSync(process.execPath, [CLI, ...args], { cwd, encoding: 'utf8' });
    if (run.status !== 0) {
      process.stderr.write(run.stdout + run.stderr);
      return 2;
    }
    const found = differences(readTree(output), readTree(GENERATED));
    if (found.length > 0) {
      const lines = found.map((line) => `  ${line}\n`).join('');
      process.stderr.write(`src/api/generated is stale; run npm run api:gen\n${lines}`);
      return 1;
    }
    process.stdout.write('src/api/generated matches openapi.json\n');
    return 0;
  } finally {
    rmSync(temp, { recursive: true, force: true });
  }
}

process.exitCode = main();
