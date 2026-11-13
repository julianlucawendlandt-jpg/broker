// What every end-to-end test needs: the service's API, the TinyRibo inputs, and cleanup.
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { expect, type APIRequestContext, type Page } from '@playwright/test';

/** The service's API, reached directly (the app reaches it through the Vite proxy). */
export const API = process.env.API_BASE_URL ?? 'http://127.0.0.1:8765/api/v1';

const DATA = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'test', 'data');
export const TINY_RIBO = path.join(DATA, 'tiny_ribo');
export const TINY_RIBO_RNA = path.join(DATA, 'tiny_ribo_rna');
export const manifestOf = (folder: string) => path.join(folder, 'manifest.toml');

export async function requireService(request: APIRequestContext): Promise<void> {
  const health = await request.get(`${API}/health`).catch(() => null);
  if (health === null || !health.ok()) {
    throw new Error(`no service at ${API}: start it with "python -m service --executor inline"`);
  }
}

/** Delete every dataset the tests registered (each test starts from an empty registry). */
export async function deleteAllDatasets(request: APIRequestContext): Promise<void> {
  const list = (await (await request.get(`${API}/datasets`)).json()) as { id: string }[];
  for (const ds of list) await request.delete(`${API}/datasets/${ds.id}`);
}

/** The id in the page's URL after `prefix` (e.g. "/datasets/"). */
export function idInUrl(page: Page, prefix: string): string {
  const pathname = new URL(page.url()).pathname;
  expect(pathname.startsWith(prefix)).toBe(true);
  return decodeURIComponent(pathname.slice(prefix.length).split('/')[0] ?? '');
}

/** Register a manifest through the app's path tab. */
export async function registerByPath(page: Page, manifest: string): Promise<void> {
  await page.goto('/datasets/new');
  await page.getByLabel(/Absolute path/).fill(manifest);
  await page.getByRole('button', { name: 'Register' }).click();
}
