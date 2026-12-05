import {resolve} from 'node:path';
import tailwindcss from '@tailwindcss/vite';
import basicSsl from '@vitejs/plugin-basic-ssl';
import react from '@vitejs/plugin-react';
import {defineConfig} from 'vite';

export default defineConfig(({mode}) => {
  // `npm run dev:phone` = `vite --host --mode phone`: HTTPS with a self-signed certificate, so a
  // phone on the same Wi-Fi may use the camera (browsers only allow it on HTTPS or localhost).
  const phone = mode === 'phone';
  return {
    // Relative base so the built site works from any folder or host path.
    base: './',
    plugins: [react(), tailwindcss(), phone && basicSsl()],
    server: {
      // The API is reached through the dev server: the page calls /api/... on its own origin, so
      // there is no CORS or mixed-content (https page -> http API) problem, and it also works from
      // a phone, where "localhost" would be the phone itself.
      proxy: {'/api': 'http://localhost:8000'},
    },
    build: {
      // Frame sequence and media live in public/ and are served as-is.
      target: 'es2020',
      // One site, several pages: the homepage and the steps of the customer flow.
      rollupOptions: {
        input: {
          main: resolve(__dirname, 'index.html'),
          start: resolve(__dirname, 'start.html'),
          camera: resolve(__dirname, 'camera.html'),
        },
      },
    },
  };
});
