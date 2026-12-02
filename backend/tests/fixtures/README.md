# Test fixtures

Real face photos are **not** committed to git (privacy): `*.jpg`, `*.jpeg` and `*.png` here are
gitignored. Tests that need a photo are skipped with a clear message when it is missing.

| File | Used by | What it should be |
|---|---|---|
| `face_front.jpg` | `tests/test_face.py` | One person, facing the camera, head level, eyes open, face clearly visible. Strip metadata (EXIF/GPS) before adding it. |
