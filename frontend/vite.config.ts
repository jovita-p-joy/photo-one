import {resolve} from 'node:path';
import tailwindcss from '@tailwindcss/vite';
import basicSsl from '@vitejs/plugin-basic-ssl';
import react from '@vitejs/plugin-react';
import {defineConfig, type Connect, type Plugin} from 'vite';

/** Where FastAPI listens (override with PHOTOONE_API=http://host:port). */
const API = process.env.PHOTOONE_API ?? 'http://localhost:8000';

/** Every page of the site: one HTML file + one React root each (no client-side router). */
const PAGES = ['index', 'start', 'camera', 'check', 'pay', 'orders', 'verify-email', 'login', 'register', 'account', 'admin'];

/**
 * Pretty URLs -> the HTML file that renders them. /orders/{id} and /verify-email are the
 * links the backend puts in its emails, so they must work exactly as written. The page reads
 * the id from location.pathname. The production web server does the same rewrites
 * (docs/DECISIONS.md has the nginx block).
 */
function rewrite(url: string): string | null {
  const [path, query = ''] = url.split('?');
  const q = query ? `?${query}` : '';
  if (/^\/orders\/[^/]+\/?$/.test(path)) return `/orders.html${q}`;
  const name = path.replace(/^\/|\/$/g, '');
  if (PAGES.includes(name) && name !== 'index') return `/${name}.html${q}`;
  return null;
}

function prettyRoutes(): Plugin {
  const mw: Connect.NextHandleFunction = (req, _res, next) => {
    const to = req.url && rewrite(req.url);
    if (to) req.url = to;
    next();
  };
  return {
    name: 'pretty-routes',
    // Runs before Vite's own HTML handling, in `vite` (dev) and `vite preview` (the built site).
    configureServer: (server) => void server.middlewares.use(mw),
    configurePreviewServer: (server) => void server.middlewares.use(mw),
  };
}

export default defineConfig(({mode}) => {
  // `npm run dev:phone` = `vite --host --mode phone`: HTTPS with a self-signed certificate, so a
  // phone on the same Wi-Fi may use the camera (browsers only allow it on HTTPS or localhost).
  const phone = mode === 'phone';
  // The API is reached through this server: the page calls /api/... on its own origin, so there
  // is no CORS or mixed-content problem, the session cookie is same-origin, and it also works
  // from a phone (where "localhost" would be the phone itself). /mock-pay is the test payment
  // page, also served by FastAPI. Production does the same on one domain.
  // xfwd adds X-Forwarded-For: uvicorn trusts it from 127.0.0.1 (its default), so the API's
  // per-IP rate limits see the real phone/laptop address, not the proxy's.
  const target = {target: API, xfwd: true};
  const proxy = {'/api': target, '/mock-pay': target};
  // Vite answers only requests for hosts it knows (DNS-rebinding guard). The demo tunnel
  // (backend\scripts\demo_up.ps1) arrives as <random>.trycloudflare.com.
  const allowedHosts = ['.trycloudflare.com'];
  return {
    // Absolute base: pages at nested paths (/orders/abc) must still find /assets/... .
    base: '/',
    plugins: [prettyRoutes(), react(), tailwindcss(), phone && basicSsl()],
    server: {proxy, allowedHosts},
    preview: {proxy, allowedHosts},
    // onnxruntime-web finds its .wasm next to its own file (new URL(..., import.meta.url)); the
    // dev server's dependency pre-bundling would move the JS and break that path.
    optimizeDeps: {exclude: ['onnxruntime-web']},
    build: {
      // Frame sequence and media live in public/ and are served as-is.
      target: 'es2020',
      rollupOptions: {
        input: Object.fromEntries(PAGES.map((p) => [p === 'index' ? 'main' : p, resolve(__dirname, `${p}.html`)])),
      },
    },
  };
});
