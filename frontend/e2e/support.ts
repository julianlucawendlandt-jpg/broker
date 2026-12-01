// What every end-to-end test needs: the service's API, the test inputs, and cleanup.
import { copyFile, mkdtemp, readdir, readFile, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { expect, type APIRequestContext, type Page } from '@playwright/test';

/** The service's API, reached directly (the app reaches it through the Vite proxy). */
export const API = process.env.API_BASE_URL ?? 'http://127.0.0.1:8765/api/v1';

const DATA = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'test', 'data');
export const TINY_RIBO = path.join(DATA, 'tiny_ribo');
export const TINY_RIBO_RNA = path.join(DATA, 'tiny_ribo_rna');
export const TINY_MPRA = path.join(DATA, 'tiny_mpra');
/** The stored MPRA test adapter as exported (builder spec 9.6). */
export const STORED_ZIP = path.join(DATA, 'mpra_polysome_stored-1.0.0.zip');
export const STORED = 'mpra_polysome_stored';
export const manifestOf = (folder: string) => path.join(folder, 'manifest.toml');

export async function requireService(request: APIRequestContext): Promise<void> {
  const health = await request.get(`${API}/health`).catch(() => null);
  if (health === null || !health.ok()) {
    throw new Error(`no service at ${API}: start it with "python -m service --executor inline"`);
  }
}

/** Delete every dataset, then every snapshot (each test starts from empty storage). */
export async function deleteAllDatasets(request: APIRequestContext): Promise<void> {
  const list = (await (await request.get(`${API}/datasets`)).json()) as { id: string }[];
  for (const ds of list) await request.delete(`${API}/datasets/${ds.id}`);
  const snapshots = (await (await request.get(`${API}/snapshots`)).json()) as { id: string }[];
  for (const s of snapshots) await request.delete(`${API}/snapshots/${s.id}`);
}

/** The id in the page's URL after `prefix` (e.g. "/datasets/"). */
export function idInUrl(page: Page, prefix: string): string {
  const pathname = new URL(page.url()).pathname;
  expect(pathname.startsWith(prefix)).toBe(true);
  return decodeURIComponent(pathname.slice(prefix.length).split('/')[0] ?? '');
}

/** Upload a dataset folder (no subfolders) through the app's Upload folder tab. */
export async function uploadFolder(page: Page, folder: string): Promise<void> {
  await page.goto('/datasets/new');
  await page.getByLabel('Dataset folder').setInputFiles(folder);
  await page.getByRole('button', { name: 'Upload' }).click();
}

/**
 * Register a dataset folder (no subfolders) through the API: a snapshot staged one PUT per
 * file, committed, then registered.
 */
export async function registerFolder(
  request: APIRequestContext,
  folder: string,
): Promise<{ id: string; fingerprint: string }> {
  const created = await request.post(`${API}/snapshots`);
  expect(created.status()).toBe(201);
  const { id } = (await created.json()) as { id: string };
  for (const name of (await readdir(folder)).sort()) {
    const put = await request.put(`${API}/snapshots/${id}/files/${encodeURIComponent(name)}`, {
      headers: { 'Content-Type': 'application/octet-stream' },
      data: await readFile(path.join(folder, name)),
    });
    expect(put.status()).toBe(200);
  }
  expect((await request.post(`${API}/snapshots/${id}/commit`)).status()).toBe(200);
  const registered = await request.post(`${API}/datasets`, { data: { snapshot_id: id } });
  expect(registered.status()).toBe(201);
  return (await registered.json()) as { id: string; fingerprint: string };
}

/** Delete every dataset, every draft and every published version of the stored adapter. */
export async function deleteBuilderState(request: APIRequestContext): Promise<void> {
  await deleteAllDatasets(request);
  const drafts = (await (await request.get(`${API}/adapter-drafts`)).json()) as { id: string }[];
  for (const d of drafts) await request.delete(`${API}/adapter-drafts/${d.id}`);
  const versions = await request.get(`${API}/adapters/${STORED}/versions`);
  if (!versions.ok()) return; // none published
  for (const v of (await versions.json()) as { version: string }[]) {
    await request.delete(`${API}/adapters/${STORED}/${v.version}`);
  }
}

/** A copy of TinyMPRA whose manifest names `adapter`, pinned to `version` when given. */
export async function tinyMpraNaming(adapter: string, version?: string): Promise<string> {
  const folder = await mkdtemp(path.join(tmpdir(), 'tiny_mpra-'));
  for (const file of ['r1.csv', 'r2.csv']) {
    await copyFile(path.join(TINY_MPRA, file), path.join(folder, file));
  }
  const manifest = await readFile(manifestOf(TINY_MPRA), 'utf8');
  const pin = version === undefined ? '' : `\nadapter_version = "${version}"`;
  const line = /^adapter = ".*"$/m;
  if (!line.test(manifest)) throw new Error('the TinyMPRA manifest names no adapter');
  await writeFile(manifestOf(folder), manifest.replace(line, `adapter = "${adapter}"${pin}`));
  return folder;
}
