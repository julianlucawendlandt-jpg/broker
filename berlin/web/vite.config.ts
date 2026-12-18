import { resolve } from 'node:path';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

// Sieben eigenstaendige Seiten: eine Uebersicht und je ein kleines Frontend pro Use Case.
// base './' macht den Build an jedem Ort lauffaehig (Unterordner, GitHub Pages, lokal geoeffnet).
const pages = ['index', 'uc1', 'uc2', 'uc3', 'uc4', 'uc5', 'uc6'];

export default defineConfig({
  base: './',
  plugins: [react()],
  server: { port: 5175, strictPort: true },
  preview: { port: 4175, strictPort: true },
  build: {
    rollupOptions: {
      input: Object.fromEntries(pages.map((p) => [p, resolve(import.meta.dirname, `${p}.html`)])),
    },
  },
});
