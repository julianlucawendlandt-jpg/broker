// End-to-end tests (spec 9.6). The service must already run on 8765 (R-5, R-12: npm never
// starts Python); Playwright starts only the Vite dev server, which proxies /api to it.
import { defineConfig, devices } from '@playwright/test';

const WEB = 'http://localhost:5173';

export default defineConfig({
  testDir: 'e2e',
  fullyParallel: false, // one service, one registry: the tests share it
  workers: 1,
  retries: 0,
  timeout: 120_000,
  expect: { timeout: 30_000 },
  reporter: [['list'], ['html', { open: 'never' }]],
  use: { baseURL: WEB, trace: 'retain-on-failure' },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: { command: 'npm run dev', url: WEB, reuseExistingServer: true, timeout: 60_000 },
});
