/**
 * Before the e2e tests: check the API is up, make the fake camera video from the test photo,
 * and create a test admin (the happy path approves its WARN photo like a reviewer would).
 */
import {execFileSync} from 'node:child_process';
import {randomBytes} from 'node:crypto';
import {existsSync, statSync} from 'node:fs';
import {dirname, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {FAKE_CAMERA} from '../playwright.config';

const HERE = dirname(fileURLToPath(import.meta.url)); // ES module: no __dirname
const FRONTEND = resolve(HERE, '..');
const BACKEND = resolve(FRONTEND, '../backend');
export const PYTHON = existsSync(resolve(BACKEND, '.venv/Scripts/python.exe')) ? resolve(BACKEND, '.venv/Scripts/python.exe') : 'python';

export default async function globalSetup() {
  // 1. The API itself (the dev server is started by Playwright; its proxy needs the API).
  const health = await fetch('http://localhost:8000/health').catch(() => null);
  if (!health?.ok) {
    throw new Error('The API is not running on http://localhost:8000. Start it (cd backend; uvicorn app.main:app --reload) and the worker (python -m app.worker), then run the tests again.');
  }

  // 2. The test photo -> fake camera video (only when the photo is newer).
  const photo = process.env.E2E_PHOTO ?? resolve(BACKEND, 'tests/fixtures/face_front.jpg');
  if (!existsSync(photo)) {
    throw new Error(`Test photo not found: ${photo}. Put a real face photo there (see backend/tests/fixtures/README.md) or set E2E_PHOTO.`);
  }
  process.env.E2E_PHOTO = photo; // the retake test uploads it as a file
  if (!existsSync(FAKE_CAMERA) || statSync(FAKE_CAMERA).mtimeMs < statSync(photo).mtimeMs) {
    execFileSync(PYTHON, [resolve(HERE, 'make_fixtures.py'), photo, FAKE_CAMERA], {stdio: 'inherit'});
  }

  // 3. A test admin with a fresh random password (passed by environment, never on a command line).
  process.env.E2E_ADMIN_EMAIL ??= 'e2e-admin@example.com';
  process.env.E2E_ADMIN_PASSWORD = randomBytes(18).toString('base64url');
  execFileSync(PYTHON, [resolve(HERE, 'ensure_admin.py')], {stdio: 'inherit', env: process.env});
}
