"""Private file storage behind a small interface, so S3/R2 can replace the local disk later
without changing any caller.

    save(key, data, content_type)   write (overwrites)
    open(key) -> bytes              read; FileNotFoundError if missing
    delete(key)                     remove; no error if already gone
    signed_url(key, file_id, ttl)   a short-lived URL the browser can download from

LocalStorage keeps files under backend/storage/ (gitignored) and its signed URLs point at our
own API (/api/files/...), which checks the signature and payment before serving the bytes.
An R2 implementation would return a presigned bucket URL instead; then the paid check happens
only when the URL is issued (GET /api/orders/{id}/files), which it already does.
"""
from __future__ import annotations

import uuid
from pathlib import Path
from typing import Protocol

from app import signing
from app.config import get_settings


CONTENT_TYPES = {"jpg": "image/jpeg", "png": "image/png", "pdf": "application/pdf"}


class Storage(Protocol):
    def save(self, key: str, data: bytes, content_type: str) -> None: ...
    def open(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...
    def signed_url(self, key: str, file_id: uuid.UUID, ttl_s: int | None = None) -> str: ...


class LocalStorage:
    def __init__(self, root: Path | str):
        self.root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        # Keys are made by our code (orders/<uuid>/<uuid>.jpg), but refuse anything that would
        # escape the storage folder (absolute paths, ".."), just in case.
        p = (self.root / key).resolve()
        if not p.is_relative_to(self.root):
            raise ValueError(f"storage key outside the storage folder: {key!r}")
        return p

    def save(self, key: str, data: bytes, content_type: str) -> None:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".part")
        tmp.write_bytes(data)
        tmp.replace(p)  # atomic rename: a reader never sees a half-written file

    def open(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def signed_url(self, key: str, file_id: uuid.UUID, ttl_s: int | None = None) -> str:
        exp, sig = signing.sign(file_id, ttl_s)
        return f"/api/files/{file_id}?exp={exp}&sig={sig}"


_storage: Storage | None = None


def get_storage() -> Storage:
    """The process-wide storage (tests replace it with set_storage)."""
    global _storage
    if _storage is None:
        _storage = LocalStorage(get_settings().storage_dir)
    return _storage


def set_storage(storage: Storage | None) -> None:
    global _storage
    _storage = storage
