/**
 * Demo build switch. `npm run build:demo` (vite.demo.config.ts) sets VITE_DEMO=true: the whole
 * customer site as a static site with NO server. The start -> camera -> result flow then runs
 * in the browser (src/try), API calls are not made, and pages that need the server say so
 * (FullVersionOnly). In the normal build this is false and the demo code is dropped by the
 * bundler (`if (DEMO)` on a constant).
 */
export const DEMO: boolean = import.meta.env.VITE_DEMO === 'true';

/** Where the full system's code is. */
export const REPO_URL = 'https://github.com/jovita-p-joy/photo-one';
