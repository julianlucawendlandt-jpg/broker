// E2E-09 (discovery spec 10.4): feature discovery against the real service with the discovery
// test doubles (python -m service --executor inline --discovery-test-modules), on the demo
// draft of test/data/tiny_discovery: upload, run test_fixed, apply, validate, publish.
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { expect, test, type APIRequestContext } from '@playwright/test';

import { API, deleteBuilderState, requireService } from './support';

const DEMO = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  '..',
  'test',
  'data',
  'tiny_discovery',
);
const NAME = 'disc_demo';
const VERSION = '1.0.0';
// The panel sends the default scheme, whose last step's strength subsamples need 4000 units;
// the demo's 1700 suffice at cap 0.8 and subsample 0.8, so the run is started through the API.
const SCHEME = {
  type: 'adaptive',
  seed: 7,
  cap: 0.8,
  schedule: [0.8],
  strength: { b: 5, subsample: 0.8 },
};

async function deleteDemo(request: APIRequestContext): Promise<void> {
  await deleteBuilderState(request);
  await request.delete(`${API}/adapters/${NAME}/${VERSION}`);
}

test.beforeEach(async ({ request }) => {
  await requireService(request);
  const modules = (await (await request.get(`${API}/discovery/modules`)).json()) as {
    name: string;
  }[];
  test.skip(
    !modules.some((m) => m.name === 'test_fixed'),
    'start the service with --discovery-test-modules',
  );
  await deleteDemo(request);
});

test.afterAll(async ({ request }) => {
  await deleteDemo(request);
});

test('E2E-09 upload, run test_fixed, apply, validate, publish', async ({ page, request }) => {
  const created = await request.post(`${API}/adapter-drafts`, {
    data: { name: NAME, version: VERSION },
  });
  const { id } = (await created.json()) as { id: string };
  const spec = await readFile(path.join(DEMO, 'adapter.yaml'), 'utf8');
  const put = await request.put(`${API}/adapter-drafts/${id}/files/adapter.yaml`, {
    data: { text: spec },
  });
  expect(put.ok()).toBe(true);

  await page.goto(`/drafts/${id}?panel=discovery`);
  const panel = page.getByRole('tabpanel', { name: 'Discovery' });
  const files = page.getByRole('navigation', { name: 'Files' });
  await files.getByLabel('Fixture folder').setInputFiles(path.join(DEMO, 'fixture'));
  await files.getByRole('button', { name: 'Upload folder' }).click();
  await expect(files.getByText(/^3 files, \d+ bytes$/)).toBeVisible();
  await panel.getByLabel('Discovery data folder').setInputFiles(path.join(DEMO, 'data'));
  await panel.getByRole('button', { name: 'Upload folder' }).click();
  await expect(panel.getByText('Ready to run discovery.')).toBeVisible();

  const started = await request.post(`${API}/adapter-drafts/${id}/discover`, {
    data: { module: 'test_fixed', scheme: SCHEME },
  });
  expect(started.status()).toBe(202);
  await page.reload();
  const review = panel.getByRole('region', { name: /^Run r_/ });
  await expect(review.getByRole('table')).toContainText('disc_kmer_atgat');
  await review.getByRole('button', { name: 'Apply' }).click();
  await expect(panel.getByText('Discovered features are applied.')).toBeVisible();
  const editor = page.getByRole('textbox', { name: 'Editor for adapter.yaml' });
  await expect(editor).toContainText('disc_kmer_atgat');
  const outline = page.getByRole('navigation', { name: 'Outline' });
  await expect(outline.getByText('discovered')).toHaveCount(6);

  await page.getByRole('button', { name: 'Validate' }).click();
  await expect(page.getByText('Passed', { exact: true })).toBeVisible();
  const publish = page.getByRole('button', { name: 'Publish' });
  await expect(publish).toBeEnabled();
  await publish.click();
  await page.getByRole('dialog').getByRole('button', { name: 'Publish' }).click();
  await page.waitForURL(`**/adapters/${NAME}?version=${VERSION}`);
});
