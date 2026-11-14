// E2E-06 to E2E-08 (builder spec 9.6): the adapter builder against the real service, with the
// stored MPRA test adapter and TinyMPRA.
import { readFile } from 'node:fs/promises';
import path from 'node:path';

import { expect, test, type APIRequestContext, type Page } from '@playwright/test';

import {
  API,
  deleteBuilderState,
  idInUrl,
  manifestOf,
  registerByPath,
  requireService,
  STORED,
  STORED_ZIP,
  TINY_MPRA,
  tinyMpraNaming,
} from './support';

const VERSION = '1.0.0'; // the version in the zip's adapter.yaml
const STAR = 'logic/features.star';

test.beforeEach(async ({ request }) => {
  await requireService(request);
  await deleteBuilderState(request);
});

test.afterAll(async ({ request }) => {
  await deleteBuilderState(request);
});

/** Import the test adapter's zip on /adapters; the new draft's id. */
async function importZip(page: Page): Promise<string> {
  await page.goto('/adapters');
  await page.getByLabel('Import zip').setInputFiles(STORED_ZIP);
  await page.waitForURL(/\/drafts\//);
  await expect(page.getByRole('textbox', { name: 'Editor for adapter.yaml' })).toBeVisible();
  return idInUrl(page, '/drafts/');
}

/** A stage row of the Validation panel. */
const stage = (page: Page, name: string) => page.getByRole('listitem', { name: `Stage ${name}` });

/** Poll until `done` holds for the JSON at `url`. */
async function waitFor<T>(request: APIRequestContext, url: string, done: (body: T) => boolean) {
  for (;;) {
    const body = (await (await request.get(url)).json()) as T;
    if (done(body)) return body;
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
}

test('E2E-06 import, fixture, validate, publish, register TinyMPRA with it', async ({
  page,
  request,
}) => {
  const id = await importZip(page);

  // A nested path round-trips through the real server (CB-03): create, type, reload, delete.
  await page.getByRole('button', { name: 'New file' }).click();
  await page.getByLabel('New logic file').fill('extra');
  await page.getByRole('button', { name: 'Create' }).click();
  const extra = page.getByRole('textbox', { name: 'Editor for logic/extra.star' });
  await extra.click();
  await page.keyboard.type('EXTRA = 1');
  await expect(page.locator('.save-status')).toHaveText('Saved');
  await page.reload();
  await expect(extra).toContainText('EXTRA = 1');
  const file = await request.get(`${API}/adapter-drafts/${id}/files/logic%2Fextra.star`);
  expect(((await file.json()) as { text: string }).text).toBe('EXTRA = 1');
  await page.getByRole('button', { name: 'Delete logic/extra.star' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Delete' }).click();
  await expect(page.getByRole('button', { name: 'Delete logic/extra.star' })).toHaveCount(0);

  const fixture = await tinyMpraNaming(STORED);
  await page.getByLabel('Fixture folder').setInputFiles(fixture);
  await page.getByRole('button', { name: 'Upload folder' }).click();
  await expect(page.getByRole('progressbar', { name: 'Upload' })).toHaveAttribute(
    'aria-valuenow',
    '100',
  );
  await expect(page.getByText(/^3 files, \d+ bytes$/)).toBeVisible();

  await page.getByRole('button', { name: 'Validate' }).click();
  await expect(page.getByText('Passed', { exact: true })).toBeVisible();
  for (const name of ['spec', 'logic', 'build', 'conformance']) {
    await expect(stage(page, name)).toContainText('OK');
  }

  const publish = page.getByRole('button', { name: 'Publish' });
  await expect(publish).toBeEnabled();
  await publish.click();
  await page.getByRole('dialog').getByRole('button', { name: 'Publish' }).click();
  await page.waitForURL(`**/adapters/${STORED}?version=${VERSION}`);
  await expect(page.getByLabel('Version')).toHaveValue(VERSION);

  await registerByPath(page, manifestOf(await tinyMpraNaming(STORED, VERSION)));
  await page.waitForURL(/\/datasets\/ds_/);
  await expect(page.getByRole('link', { name: `${STORED} ${VERSION}` })).toHaveAttribute(
    'href',
    `/adapters/${STORED}?version=${VERSION}`,
  );
});

test('E2E-07 a logic file that raises fails validation at build; Publish stays disabled', async ({
  page,
  request,
}) => {
  const id = await importZip(page);
  const route = `${API}/adapter-drafts/${id}/files/${encodeURIComponent(STAR)}`;
  const { text } = (await (await request.get(route)).json()) as { text: string };
  const broken = text.replace('["uaug"]\n', '["no_such_key"]\n');
  expect(broken).not.toBe(text);
  expect((await request.put(route, { data: { text: broken } })).ok()).toBe(true);

  await page.reload();
  await page.getByRole('button', { name: 'Validate' }).click();
  await expect(page.getByText('Failed', { exact: true }).first()).toBeVisible();
  const build = stage(page, 'build');
  await expect(build).toContainText('Failed');
  await expect(build).toContainText('STARLARK_RUNTIME');
  await expect(stage(page, 'conformance')).toContainText('Skipped');
  await expect(page.getByRole('button', { name: 'Publish' })).toBeDisabled();
});

test('E2E-08 a run with the published stored adapter gives the built-in verdicts', async ({
  page,
  request,
}) => {
  test.setTimeout(900_000);
  // Publish the test adapter through the API: E2E-06 covers doing it in the app.
  const zip = { name: path.basename(STORED_ZIP), mimeType: 'application/zip' };
  const imported = await request.post(`${API}/adapters/import`, {
    multipart: { file: { ...zip, buffer: await readFile(STORED_ZIP) } },
  });
  const draft = (await imported.json()) as { id: string };
  await request.post(`${API}/adapter-drafts/${draft.id}/validate`);
  await waitFor<{ last_validation: { ok: boolean } | null }>(
    request,
    `${API}/adapter-drafts/${draft.id}`,
    (d) => d.last_validation !== null,
  );
  expect((await request.post(`${API}/adapter-drafts/${draft.id}/publish`)).ok()).toBe(true);

  // The built-in run, through the API.
  const builtin = (await (
    await request.post(`${API}/datasets`, { data: { manifest_path: manifestOf(TINY_MPRA) } })
  ).json()) as { id: string };
  const run = (await (
    await request.post(`${API}/runs`, { data: { dataset: builtin.id } })
  ).json()) as {
    id: string;
  };
  await waitFor<{ status: string }>(request, `${API}/runs/${run.id}`, (r) =>
    ['SUCCEEDED', 'FAILED', 'CANCELLED'].includes(r.status),
  );
  const expected = (await (await request.get(`${API}/runs/${run.id}/verdicts`)).json()) as {
    hypothesis: string;
    label: string;
  }[];
  expect(expected.length).toBeGreaterThan(0);

  // The stored run, through the app.
  await registerByPath(page, manifestOf(await tinyMpraNaming(STORED, VERSION)));
  await page.waitForURL(/\/datasets\/ds_/);
  await page.getByRole('link', { name: 'New run' }).click();
  // TinyMPRA's manifest chooses no hypotheses: the API run takes them all, the form asks.
  const hypotheses = page.getByRole('group', { name: 'Hypotheses' }).getByRole('checkbox');
  await expect(hypotheses).toHaveCount(expected.length);
  for (const box of await hypotheses.all()) await box.check();
  await expect(page.getByRole('button', { name: 'Start run' })).toBeEnabled();
  await page.getByRole('button', { name: 'Start run' }).click();
  await page.waitForURL(/\/runs\//);
  await expect(page.getByRole('article')).toHaveCount(expected.length, { timeout: 600_000 });
  for (const v of expected) {
    const card = page.getByRole('article', { name: `Verdict for ${v.hypothesis}`, exact: true });
    await expect(card).toContainText(v.label);
  }
});
