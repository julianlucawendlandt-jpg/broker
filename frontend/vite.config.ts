import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

// The service the dev server proxies /api to (python -m service, API spec section 8).
const SERVICE = 'http://127.0.0.1:8765';

export default defineConfig({
  plugins: [react()],
  server: { port: 5173, strictPort: true, proxy: { '/api': SERVICE } },
  preview: { port: 4173, strictPort: true, proxy: { '/api': SERVICE } },
  test: {
    // Domain and contract tests need no DOM; component, screen and hook tests run in jsdom.
    projects: [
      {
        extends: true,
        test: {
          name: 'node',
          environment: 'node',
          include: ['test/{domain,api,lint}/**/*.test.ts'],
        },
      },
      {
        extends: true,
        test: {
          name: 'dom',
          environment: 'jsdom',
          include: ['test/{state,ui,screens}/**/*.test.{ts,tsx}'],
          setupFiles: ['test/setup-dom.ts'],
        },
      },
    ],
    coverage: {
      provider: 'v8',
      include: ['src/**/*.{ts,tsx}'],
      exclude: ['src/api/generated/**', 'src/main.tsx'],
      thresholds: {
        'src/domain/**': { lines: 100 },
        'src/api/**': { lines: 90 },
        'src/state/**': { lines: 90 },
      },
    },
  },
});
