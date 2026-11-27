import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

// The service the dev server proxies /api to (python -m service; WF_SERVICE overrides it).
// Port 5174, so this app runs next to the general frontend on 5173.
const SERVICE = process.env.WF_SERVICE ?? 'http://127.0.0.1:8765';

export default defineConfig({
  plugins: [react()],
  server: { port: 5174, strictPort: true, proxy: { '/api': SERVICE } },
  preview: { port: 4174, strictPort: true, proxy: { '/api': SERVICE } },
  test: { environment: 'node', include: ['test/**/*.test.ts'] },
});
