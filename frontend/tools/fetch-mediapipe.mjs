// Puts the MediaPipe files the camera page needs into public/, so they are served by our own
// site (no CDN at runtime). Runs automatically before `npm run dev`, `dev:phone` and `build`.
//   public/mediapipe/wasm/  <- copied from node_modules/@mediapipe/tasks-vision/wasm
//   public/models/face_landmarker.task  <- copied from backend/engine/models/ if it exists
//                                          (same model the server uses), else downloaded once
// Both folders are gitignored: they are build inputs, not source.
import {copyFileSync, existsSync, mkdirSync, statSync, writeFileSync} from 'node:fs';
import {dirname, join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const MODEL_URL =
  'https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task';

// Only the non-module loader pair: FilesetResolver.forVisionTasks(path) uses these by default.
const wasmSrc = join(root, 'node_modules/@mediapipe/tasks-vision/wasm');
const wasmDst = join(root, 'public/mediapipe/wasm');
mkdirSync(wasmDst, {recursive: true});
for (const name of ['vision_wasm_internal.js', 'vision_wasm_internal.wasm']) {
  const src = join(wasmSrc, name);
  const dst = join(wasmDst, name);
  // Copy when missing or when the installed package changed (different size).
  if (!existsSync(dst) || statSync(dst).size !== statSync(src).size) copyFileSync(src, dst);
}

const modelDst = join(root, 'public/models/face_landmarker.task');
if (!existsSync(modelDst)) {
  mkdirSync(dirname(modelDst), {recursive: true});
  const backendModel = join(root, '../backend/engine/models/face_landmarker.task');
  if (existsSync(backendModel)) {
    copyFileSync(backendModel, modelDst);
    console.log('[mediapipe] model copied from backend/engine/models');
  } else {
    console.log('[mediapipe] downloading face_landmarker.task (3.6 MB)...');
    const res = await fetch(MODEL_URL);
    if (!res.ok) throw new Error(`model download failed: HTTP ${res.status}`);
    writeFileSync(modelDst, Buffer.from(await res.arrayBuffer()));
  }
}
