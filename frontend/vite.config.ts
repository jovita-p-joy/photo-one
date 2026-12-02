import {resolve} from 'node:path';
import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import {defineConfig} from 'vite';

export default defineConfig({
  // Relative base so the built site works from any folder or host path.
  base: './',
  plugins: [react(), tailwindcss()],
  build: {
    // Frame sequence and media live in public/ and are served as-is.
    target: 'es2020',
    // Two pages, one site: the homepage and the start of the customer flow.
    rollupOptions: {
      input: {
        main: resolve(__dirname, 'index.html'),
        start: resolve(__dirname, 'start.html'),
      },
    },
  },
});
