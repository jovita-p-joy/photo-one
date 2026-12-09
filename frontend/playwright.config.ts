import {dirname, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {defineConfig, devices} from '@playwright/test';

/**
 * End-to-end tests: a real browser through the whole customer flow, against the real API and
 * worker (start them first: see README "End-to-end tests"). Chromium only: it is the browser
 * that can fake a webcam from a video file.
 */
const HERE = dirname(fileURLToPath(import.meta.url)); // ES module: no __dirname
export const FAKE_CAMERA = resolve(HERE, 'e2e/.fixtures/face.y4m');

export default defineConfig({
  testDir: './e2e',
  globalSetup: './e2e/global-setup.ts',
  // Per test. The worker checks a photo in seconds (the first one also loads the models), and
  // the happy/admin tests then wait for the final files (helpers.ts FINAL_READY_TIMEOUT).
  timeout: 420_000,
  expect: {timeout: 15_000},
  workers: 1, // the API rate-limits uploads per IP; one test at a time stays well under it
  reporter: [['list']],
  use: {
    baseURL: 'http://localhost:5173',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [
    {
      name: 'chromium',
      use: {
        ...devices['Desktop Chrome'],
        launchOptions: {
          args: [
            '--use-fake-ui-for-media-stream', // allow the camera without the permission prompt
            '--use-fake-device-for-media-stream', // a fake webcam…
            `--use-file-for-fake-video-capture=${FAKE_CAMERA}`, // …showing our test photo
          ],
        },
      },
    },
  ],
  webServer: {
    command: 'npx vite --port 5173 --strictPort',
    url: 'http://localhost:5173/start.html',
    reuseExistingServer: true,
    timeout: 60_000,
  },
});
