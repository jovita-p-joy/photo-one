/**
 * The demo build: the WHOLE customer site as a static site with no server
 * (`npm run build:demo` -> dist-demo/, deployed on Vercel, see vercel.json).
 * Same pages, plugins and routes as vite.config.ts (merged from it), plus:
 * - VITE_DEMO=true (src/demo/mode.ts): start -> camera -> result runs in the browser, API calls
 *   are not made, server-only pages show "Available in the full version";
 * - a Content-Security-Policy on every built page (below);
 * - /try (the earlier demo address) redirects to the start page.
 */
import {defineConfig, mergeConfig, type Connect, type Plugin, type UserConfig} from 'vite';
import base from './vite.config';

/**
 * Content-Security-Policy of every built page (a <meta> tag, so the same policy holds on
 * Vercel and in `npm run preview:demo`; not in dev, whose inline scripts it would block).
 * connect-src 'self': the page can only talk to its own site, so the photo provably cannot be
 * sent anywhere. It also blocks MediaPipe's built-in usage logging (task name and timings,
 * POSTed to odml.pa.googleapis.com every 60 s; tasks-vision has no option to turn it off),
 * which then stops after its first failed send. 'wasm-unsafe-eval' lets the WASM run;
 * fonts come from Google Fonts like on the main site.
 */
const CSP = [
  "default-src 'self'",
  "script-src 'self' 'wasm-unsafe-eval'",
  "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
  'font-src https://fonts.gstatic.com',
  "img-src 'self' blob: data:",
  "media-src 'self' blob:",
  "connect-src 'self'",
  "worker-src 'self' blob:",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'none'",
].join('; ');

function contentSecurityPolicy(): Plugin {
  return {
    name: 'demo-csp',
    apply: 'build',
    transformIndexHtml: (html) => html.replace('<head>', `<head>\n    <meta http-equiv="Content-Security-Policy" content="${CSP}" />`),
  };
}

/** /try and /try/ -> 302 to /start (vercel.json has the same redirect). */
function tryRedirect(): Plugin {
  const mw: Connect.NextHandleFunction = (req, res, next) => {
    const path = (req.url ?? '').split('?')[0];
    if (path !== '/try' && path !== '/try/') return next();
    res.statusCode = 302;
    res.setHeader('Location', '/start');
    res.end();
  };
  return {
    name: 'demo-try-redirect',
    configureServer: (server) => void server.middlewares.use(mw),
    configurePreviewServer: (server) => void server.middlewares.use(mw),
  };
}

export default defineConfig((env) => {
  const shared = (typeof base === 'function' ? base(env) : base) as UserConfig;
  return mergeConfig(shared, {
    plugins: [tryRedirect(), contentSecurityPolicy()],
    define: {'import.meta.env.VITE_DEMO': JSON.stringify('true')},
    // The rule JSON is imported from ../backend/engine/rules (bundled at build time).
    server: {fs: {allow: ['..']}},
    build: {outDir: 'dist-demo'},
  } satisfies UserConfig);
});
