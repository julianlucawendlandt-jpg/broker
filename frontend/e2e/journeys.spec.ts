// E2E-01 to E2E-05 (spec 9.6): the app against the real service on TinyRibo.
import { readFile } from 'node:fs/promises';

import { expect, test, type Page } from '@playwright/test';

import {
  API,
  deleteAllDatasets,
  idInUrl,
  manifestOf,
  registerByPath,
  requireService,
  TINY_RIBO,
  TINY_RIBO_RNA,
} from './support';

test.beforeEach(async ({ request }) => {
  await requireService(request);
  await deleteAllDatasets(request);
});

test.afterAll(async ({ request }) => {
  await deleteAllDatasets(request);
});

/** From a dataset's page: start a run with the default settings; returns the run id. */
async function startDefaultRun(page: Page): Promise<string> {
  await page.getByRole('link', { name: 'New run' }).click();
  await expect(page.getByText(/1 spec, 18 tasks/)).toBeVisible();
  await page.getByRole('button', { name: 'Start run' }).click();
  await page.waitForURL(/\/runs\//);
  return idInUrl(page, '/runs/');
}

test('E2E-01 path, detail, run, verdicts equal to the API', async ({ page, request }) => {
  await registerByPath(page, manifestOf(TINY_RIBO));
  await page.waitForURL(/\/datasets\/ds_/);
  await expect(page.getByText(/Units kept:\s*2 of 6/)).toBeVisible();

  const runId = await startDefaultRun(page);
  const cards = page.getByRole('article');
  await expect(cards).toHaveCount(2);

  const verdicts = (await (await request.get(`${API}/runs/${runId}/verdicts`)).json()) as {
    hypothesis: string;
    label: string;
  }[];
  for (const v of verdicts) {
    await expect(page.getByRole('article', { name: `Verdict for ${v.hypothesis}` })).toContainText(
      v.label,
    );
  }
  const run = (await (await request.get(`${API}/runs/${runId}`)).json()) as {
    progress: { tasks_done: number; tasks_total: number };
  };
  expect(run.progress).toMatchObject({ tasks_done: 18, tasks_total: 18 });
});

test('E2E-02 the downloaded verdicts TSV is the API one, byte for byte', async ({
  page,
  request,
}) => {
  await registerByPath(page, manifestOf(TINY_RIBO));
  await page.waitForURL(/\/datasets\/ds_/);
  const runId = await startDefaultRun(page);
  await expect(page.getByRole('article')).toHaveCount(2);

  await page.getByRole('tab', { name: 'Tables' }).click();
  await expect(page.getByRole('combobox', { name: 'Table' })).toHaveValue('verdicts');
  const [download] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('link', { name: 'Download TSV' }).click(),
  ]);
  const saved = await readFile(await download.path());
  const direct = await (await request.get(`${API}/runs/${runId}/tables/verdicts.tsv`)).body();
  expect(saved.equals(direct)).toBe(true);
});

test('E2E-03 an uploaded folder has the fingerprint of the same folder by path', async ({
  page,
  request,
}) => {
  const byPath = (await (
    await request.post(`${API}/datasets`, { data: { manifest_path: manifestOf(TINY_RIBO) } })
  ).json()) as { fingerprint: string };

  await page.goto('/datasets/new');
  await page.getByRole('tab', { name: 'Upload folder' }).click();
  await page.getByLabel('Dataset folder').setInputFiles(TINY_RIBO);
  await page.getByRole('button', { name: 'Upload' }).click();
  await page.waitForURL(/\/datasets\/ds_/);
  await expect(page.locator(`code[title="${byPath.fingerprint}"]`)).toBeVisible();
  await expect(page.getByText('UPLOAD', { exact: true })).toBeVisible();
});

test('E2E-04 an invalid manifest names the unknown adapter', async ({ page }) => {
  await registerByPath(page, manifestOf(TINY_RIBO_RNA));
  const panel = page.getByRole('alert');
  await expect(panel).toContainText('rna');
  await expect(page.getByLabel(/Absolute path/)).toHaveValue(manifestOf(TINY_RIBO_RNA));
});

// Mid-run only with a service whose runs take time (process executor, slowed job). With the
// inline executor the run may already be finished at the reload; the state after the reload
// must then still come from the server.
test('E2E-05 a reload on the run page continues from the server state', async ({ page }) => {
  await registerByPath(page, manifestOf(TINY_RIBO));
  await page.waitForURL(/\/datasets\/ds_/);
  const runId = await startDefaultRun(page);
  await page.reload();
  expect(idInUrl(page, '/runs/')).toBe(runId);
  await expect(page.getByRole('article')).toHaveCount(2);
  await expect(page.locator('.chip', { hasText: 'SUCCEEDED' })).toBeVisible();
});
