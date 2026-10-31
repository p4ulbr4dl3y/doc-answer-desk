"""Uploaded bytes: signature-checked, size-bounded, content-addressed on disk.

A browser sends a file, not a path on the server, so ingest needs a place to put the
bytes before OCR starts. The store is deliberately dumb: the name is the SHA-256 of the
content, an existing file is never rewritten, and no caller can choose a path. That makes
a retried upload idempotent and a crashed write invisible (a partially written file has a
temporary name and is never referenced).

The bytes stay on the local filesystem, next to the index, not in Postgres: a scan is
tens of megabytes and would be re-read on every backup of the vector table (ADR-0033).
"""

from __future__ import annotations

import hashlib
import os
import re
import unicodedata
from pathlib import Path

import anyio
from ocrrag_core import ConfigError, PermanentError, UnsupportedFormat

DEFAULT_UPLOADS_ROOT = Path("data/uploads")
# Every uploaded document names its source with this prefix, so an upload is recognisable
# in a list without inspecting `origin` (ADR-0033).
UPLOAD_URI_PREFIX = "upload:"
# A phone scan of a long document fits comfortably; anything bigger is a batch job, not
# an upload over Wi-Fi, and reading it into memory would be an outage waiting to happen.
MAX_UPLOAD_BYTES = 64 * 1024 * 1024
MAX_NAME_CHARS = 200
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def sniff_media_type(data: bytes) -> str:
    """The media type the bytes actually are, never the suffix a caller claims.

    Only formats the OCR engine accepts without a text layer are uploadable. A PDF with a
    `.png` name is still a PDF; a ZIP with a `.pdf` name is rejected before it reaches OCR.
    """
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    raise UnsupportedFormat(
        "upload must be a PDF, PNG or JPEG: the file signature matched none of them"
    )


def safe_name(filename: str) -> str:
    """The original file name, reduced to one safe path component.

    A browser may send `C:\\scans\\act.pdf` or a name with control characters. The name is
    metadata, not a path: only the basename survives, and an empty result becomes a stable
    word rather than a hidden document.
    """
    base = filename.replace("\\", "/").rsplit("/", 1)[-1]
    base = _CONTROL_RE.sub("", unicodedata.normalize("NFC", base)).strip()
    if not base:
        return "document"
    return base[:MAX_NAME_CHARS]


class UploadStore:
    """Content-addressed blobs under `root/<first two hash chars>/<hash>`."""

    def __init__(self, root: str | Path = DEFAULT_UPLOADS_ROOT) -> None:
        self.root = Path(root).expanduser()

    def path_for(self, digest: str) -> Path:
        if not _SHA256_RE.fullmatch(digest):
            raise ConfigError(f"not a sha256 digest: {digest!r}")
        return self.root / digest[:2] / digest

    async def read(self, digest: str) -> bytes:
        """The bytes staged under `digest`; a missing blob means the caller must re-upload.

        This is a dead end, not a retryable failure: nothing on the server can recreate
        bytes it never had, so the error says what the client should do.
        """
        path = self.path_for(digest)
        try:
            return await anyio.to_thread.run_sync(path.read_bytes)
        except FileNotFoundError as exc:
            raise PermanentError(f"staged upload {digest} is gone: upload the file again") from exc
        except OSError as exc:
            raise PermanentError(f"cannot read staged upload {digest}: {exc}") from exc

    async def put(self, data: bytes) -> str:
        """Persist the bytes once and return their SHA-256.

        The same bytes written twice are a no-op: the hash is the address, so replacing
        the file would only risk a reader seeing a half-written one.
        """
        if not data:
            raise ConfigError("upload is empty")
        if len(data) > MAX_UPLOAD_BYTES:
            raise ConfigError(f"upload is {len(data)} bytes, at most {MAX_UPLOAD_BYTES} is allowed")
        digest = hashlib.sha256(data).hexdigest()
        target = self.path_for(digest)
        if not await anyio.to_thread.run_sync(target.is_file):
            await anyio.to_thread.run_sync(self._write, target, data)
        return digest

    def _write(self, target: Path, data: bytes) -> None:
        """Write beside the target, fsync, then rename: a reader never sees a partial blob."""
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.parent / f".{target.name}.{os.getpid()}.tmp"
        try:
            with temporary.open("wb") as file:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)


__all__ = [
    "DEFAULT_UPLOADS_ROOT",
    "MAX_NAME_CHARS",
    "MAX_UPLOAD_BYTES",
    "UPLOAD_URI_PREFIX",
    "UploadStore",
    "safe_name",
    "sniff_media_type",
]
