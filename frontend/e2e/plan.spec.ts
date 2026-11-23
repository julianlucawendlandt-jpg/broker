// FE-16 to FE-20 (planning frontend spec 8): the Plan page against the real service. FE-17 runs
// `python -m data.plan` through uv, from the repository's src/ (as docs/PLANNING_USAGE.md).
import { spawnSync } from 'node:child_process';
import { mkdtemp, readFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';

import { requireService } from './support';

const SRC = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..', 'src');
const SENTENCE = /This design detects|No effect up to/;

test.beforeEach(async ({ request }) => {
  await requireService(request);
});

/** The headline's sentence. */
const headline = (page: Page) => page.getByRole('region', { name: 'Answer' }).locator('p').first();

/** Replace a text field's value (the label names it). */
async function setField(page: Page, label: string, value: string) {
  const field = page.getByLabel(label, { exact: true });
  await field.fill(value);
}

test('FE-16 the default plan shows a headline within 3 s', async ({ page }) => {
  await page.goto('/plan'); // the dev server compiles the page once; that is not the app's time
  await expect(headline(page)).toHaveText(SENTENCE);
  await page.goto('/datasets');
  const start = Date.now();
  await page.goto('/plan');
  await expect(headline(page)).toHaveText(SENTENCE);
  expect(Date.now() - start).toBeLessThan(3000);
});

test('FE-16 the slider changes the plan; the copied link opens the same plan', async ({
  page,
  context,
}) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await page.goto('/plan');
  await expect(headline(page)).toHaveText(SENTENCE);
  const before = await headline(page).textContent();

  const slider = page.getByRole('slider', { name: /Effect, on a log scale/ });
  await slider.focus();
  for (let i = 0; i < 25; i++) await slider.press('ArrowLeft'); // 1.5× down to about 1.17×
  await expect(headline(page)).not.toHaveText(before ?? '');
  const sentence = await headline(page).textContent();
  const planId = await page.getByText(/^Plan id/).textContent();

  await page.getByRole('button', { name: 'Copy link' }).click();
  const link = await page.evaluate(() => navigator.clipboard.readText());
  expect(link).toContain('/plan?v=1&');
  const other = await context.newPage();
  await other.goto(link);
  await expect(headline(other)).toHaveText(sentence ?? '');
  await expect(other.getByText(/^Plan id/)).toHaveText(planId ?? '');
});

test('FE-17 the downloaded plan.toml reproduces the power', async ({ page }) => {
  const answered = page.waitForResponse((r) => r.url().endsWith('/api/v1/plans') && r.ok());
  await page.goto('/plan?v=1&units=1000&reads=10k&lib=300&mreads=4');
  const response = (await (await answered).json()) as { summary: { power: number } };
  await expect(headline(page)).toHaveText(SENTENCE);

  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Download plan.toml' }).click();
  const dir = await mkdtemp(path.join(tmpdir(), 'plan-'));
  const file = path.join(dir, 'plan.toml');
  await (await download).saveAs(file);

  const out = path.join(dir, 'out');
  const run = spawnSync('uv', ['run', 'python', '-m', 'data.plan', file, '--out', out], {
    cwd: SRC,
    encoding: 'utf8',
  });
  expect(run.status, run.stderr).toBe(0);
  const [header, row] = (await readFile(path.join(out, 'plan_summary.tsv'), 'utf8')).split('\n');
  const power = row?.split('\t')[header?.split('\t').indexOf('power') ?? -1];
  expect(Number(power)).toBe(response.summary.power);
});

test('FE-18 the ceiling', async ({ page }) => {
  await page.goto('/plan');
  await expect(headline(page)).toHaveText(SENTENCE);
  await setField(page, 'Replicate agreement (β)', '5');
  await setField(page, 'Variants in the library', '2,000');
  const notice = page.getByRole('region', { name: 'Ceiling' });
  await expect(notice).toContainText("More sequencing won't get you there.");
  await expect(notice).toContainText(/power stops at \d+%/);
  await expect(notice).toContainText('(β = 5)');
  await expect(notice).toContainText('instead of 2,000');
});

test('FE-19 invalid input', async ({ page }) => {
  await page.goto('/plan');
  await expect(headline(page)).toHaveText(SENTENCE);
  const sent: string[] = [];
  page.on('request', (r) => {
    if (r.url().endsWith('/api/v1/plans')) sent.push(r.url());
  });

  const bins = page.getByLabel('Bins per variant (sort bins or polysome fractions)');
  await bins.fill('1');
  await expect(bins).toHaveAccessibleDescription('Enter a whole number from 2 to 64.');
  await page.waitForTimeout(1000);
  expect(sent).toEqual([]);

  await bins.fill('4');
  await setField(page, 'Variants in the library', '100');
  await setField(page, 'Variants with the feature (%)', '0.1');
  await expect(page.getByLabel('Variants with the feature (%)')).toHaveAccessibleDescription(
    /must be a share flagging 1 \.\. 99 of 100 units/,
  );
  expect(sent.length).toBeGreaterThan(0);
});

test('FE-20 accessibility', async ({ page }) => {
  await page.goto('/plan');
  await expect(headline(page)).toHaveText(SENTENCE);
  // The app header is shared by every page; its links' contrast (the accent on the header
  // surface, 4.3:1) is an app-wide finding, logged in docs/FRONTEND_SPEC_CHANGES.md G-5.
  const scan = await new AxeBuilder({ page }).exclude('.app-header').analyze();
  expect(scan.violations.map((v) => `${v.id}: ${v.help}`)).toEqual([]);

  // Every chart has its table.
  const results = page.locator('.plan-results');
  await expect(results.locator('figure.chart')).toHaveCount(1);
  await expect(results.getByRole('table', { name: /Every design/ })).toBeVisible();

  // The whole form, "More settings" opened by keyboard, is reached with Tab alone.
  const summary = page.getByText('More settings');
  await summary.focus();
  await page.keyboard.press('Enter');
  const controls = page.locator('form.plan-inputs').locator('input, select, button, summary');
  const total = await controls.count();
  const reached = new Set<string>();
  await page.getByLabel('Preset').focus();
  for (let i = 0; i < total * 2 && reached.size < total; i++) {
    const index = await page.evaluate(() => {
      const all = [
        ...document.querySelectorAll('form.plan-inputs :is(input, select, button, summary)'),
      ];
      return all.indexOf(document.activeElement as Element);
    });
    if (index >= 0) reached.add(String(index));
    await page.keyboard.press('Tab');
  }
  expect(reached.size).toBe(total);
});
