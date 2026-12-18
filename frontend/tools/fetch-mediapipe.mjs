// Puts the MediaPipe files the camera page needs into public/, so they are served by our own
// site (no CDN at runtime). Runs automatically before `npm run dev`, `dev:phone` and `build`.
//   public/mediapipe/wasm/  <- copied from node_modules/@mediapipe/tasks-vision/wasm
//   public/models/face_landmarker.task  <- copied from backend/engine/models/ if it exists
//                                          (same model the server uses), else downloaded once
//   public/models/selfie_segmenter.tflite <- downloaded once (250 KB): the live "Studio
//                                          preview" background (camera page only, not the server)
//   public/models/selfie_multiclass_256x256.tflite <- downloaded once (16 MB): the browser demo's
//                                          fallback cut-out (when MODNet can't run)
//   public/models/modnet.onnx <- downloaded once (26 MB): the browser demo's cut-out (MODNet,
//                                          Apache-2.0), pinned to one Hugging Face revision
// (onnxruntime-web's own WASM, which runs MODNet, is bundled by Vite as a hashed asset.)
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

// Person / background mask for the live studio preview. 256x256 input, float16: small and fast
// enough for phones. (The server uses its own, much larger background model.)
const SEG_URL =
  'https://storage.googleapis.com/mediapipe-models/image_segmenter/selfie_segmenter/float16/latest/selfie_segmenter.tflite';
const segDst = join(root, 'public/models/selfie_segmenter.tflite');
if (!existsSync(segDst)) {
  console.log('[mediapipe] downloading selfie_segmenter.tflite (250 KB)...');
  const res = await fetch(SEG_URL);
  if (!res.ok) throw new Error(`segmenter model download failed: HTTP ${res.status}`);
  writeFileSync(segDst, Buffer.from(await res.arrayBuffer()));
}

// The browser-only demo (/try, npm run build:demo) cuts the person out with the multiclass
// selfie model: classes background, hair, body skin, face skin, clothes, others. The hair class
// gives clean hair edges and the top of the hair for framing. Float32 is the only published
// variant. Also fetched for the normal build (one script for both; it is only 16 MB, once).
const MULTI_URL =
  'https://storage.googleapis.com/mediapipe-models/image_segmenter/selfie_multiclass_256x256/float32/latest/selfie_multiclass_256x256.tflite';
const multiDst = join(root, 'public/models/selfie_multiclass_256x256.tflite');
if (!existsSync(multiDst)) {
  console.log('[mediapipe] downloading selfie_multiclass_256x256.tflite (16 MB)...');
  const res = await fetch(MULTI_URL);
  if (!res.ok) throw new Error(`multiclass model download failed: HTTP ${res.status}`);
  writeFileSync(multiDst, Buffer.from(await res.arrayBuffer()));
}

// MODNet portrait matting (ZHKKKe/MODNet, Apache-2.0), ONNX export by Xenova. fp32: in our
// test the 8-bit "quantized" file left holes in the face (edge error 0.34) and was slower on
// CPU; fp16 was 7x slower on the WASM/CPU path. Pinned revision: the file can't change under us.
const MODNET_URL = 'https://huggingface.co/Xenova/modnet/resolve/fa2fa546052fba4c08921230a26cc69a333fca12/onnx/model.onnx';
const MODNET_BYTES = 25888640;
const modnetDst = join(root, 'public/models/modnet.onnx');
if (!existsSync(modnetDst) || statSync(modnetDst).size !== MODNET_BYTES) {
  console.log('[models] downloading MODNet modnet.onnx (26 MB)...');
  const res = await fetch(MODNET_URL);
  if (!res.ok) throw new Error(`MODNet download failed: HTTP ${res.status}`);
  const buf = Buffer.from(await res.arrayBuffer());
  if (buf.length !== MODNET_BYTES) throw new Error(`MODNet download incomplete: ${buf.length} bytes`);
  writeFileSync(modnetDst, buf);
}

