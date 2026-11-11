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
import io
import os
import re
import threading
import unicodedata
import zipfile
from pathlib import Path
from typing import NamedTuple, Protocol, runtime_checkable

import anyio
from ocrrag_core import ConfigError, PermanentError, UnsupportedFormat
from ocrrag_lib_fsutil import ensure_private_dir, ensure_private_file, open_private

DEFAULT_UPLOADS_ROOT = Path("data/uploads")
DEFAULT_PAGE_CACHE_ROOT = Path("data/cache/pages")
# A rendered scan is a few hundred kilobytes. Half a gigabyte keeps a working session
# warm for days; older pages are evicted by the time they were last opened.
MAX_PAGE_CACHE_BYTES = 512 * 1024 * 1024
# Page rasters are addressed by their long side; the renderer fixes dpi so one key is
# enough. The value stays below the service limit (200) with room to spare.
PAGE_DPI = 144
# Every uploaded document names its source with this prefix, so an upload is recognisable
# in a list without inspecting `origin` (ADR-0033).
UPLOAD_URI_PREFIX = "upload:"
# A phone scan of a long document fits comfortably; anything bigger is a batch job, not
# an upload over Wi-Fi, and reading it into memory would be an outage waiting to happen.
MAX_UPLOAD_BYTES = 64 * 1024 * 1024
# The formats an upload may be, in the order the docs list them. One tuple, because three
# consumers need the same answer: the signature check below, the browser's file picker and
# the `accept` attribute it renders. A client that guessed the list would offer a file the
# server refuses before OCR sees it.
UPLOAD_MEDIA_TYPES = (
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/tiff",
    "image/bmp",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "text/csv",
    "text/markdown",
    "text/plain",
)
MAX_NAME_CHARS = 200
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def sniff_media_type(data: bytes, hint: str = "") -> str:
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
    if data.startswith(b"RIFF") and len(data) >= 12 and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"II*\x00") or data.startswith(b"MM\x00*"):
        return "image/tiff"
    if data.startswith(b"BM"):
        return "image/bmp"
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                names = zf.namelist()
                if any(name.startswith("word/") for name in names):
                    return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                if any(name.startswith("xl/") for name in names):
                    return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        except (zipfile.BadZipFile, OSError, KeyError):
            names = ()
        raise UnsupportedFormat(
            f"file must be one of {', '.join(UPLOAD_MEDIA_TYPES)}: "
            "zip archive contains neither word/ nor xl/"
        )
    if b"\x00" not in data:
        is_text = False
        if not data and hint:
            is_text = True
        elif data:
            try:
                data.decode("utf-8")
                is_text = True
            except UnicodeDecodeError:
                is_text = False
        if is_text:
            hint_lower = hint.lower().strip()
            if hint_lower.endswith(".csv") or hint_lower in ("text/csv", "csv"):
                return "text/csv"
            if hint_lower.endswith((".md", ".markdown")) or hint_lower in (
                "text/markdown",
                "markdown",
            ):
                return "text/markdown"
            if hint_lower.endswith(".txt") or hint_lower in ("text/plain", "txt") or not hint:
                return "text/plain"
    raise UnsupportedFormat(
        f"file must be one of {', '.join(UPLOAD_MEDIA_TYPES)}: the signature matched none of them"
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


@runtime_checkable
class BlobStorage(Protocol):
    """Bytes by SHA-256: an upload today, S3 or a database tomorrow.

    `put` returns the SHA-256 of the bytes and never rewrites an existing address.
    `delete` returns True when it removed a blob and False when the blob was already
    absent. `read` raises `PermanentError` for a missing blob instead of returning empty
    bytes: an empty document is a different thing from a lost one.
    """

    async def read(self, digest: str) -> bytes: ...

    async def put(self, data: bytes) -> str: ...

    async def delete(self, digest: str) -> bool: ...


class BlobStore:
    """Content-addressed bytes under `root/<first two hash chars>/<hash>`.

    An upload and a connector document share this store: both are "bytes identified by
    their SHA-256", and a page viewer must not care which path produced them.
    """

    def __init__(self, root: str | Path = DEFAULT_UPLOADS_ROOT) -> None:
        self.root = Path(root).expanduser()

    def path_for(self, digest: str) -> Path:
        if not _SHA256_RE.fullmatch(digest):
            raise ConfigError(f"not a sha256 digest: {digest!r}")
        return self.root / digest[:2] / digest

    async def read(self, digest: str) -> bytes:
        """The bytes stored under `digest`; a missing blob is a dead end, not a retry.

        Nothing on the server can recreate bytes it never had, so the caller decides
        whether to fetch them again (a connector) or ask for a new upload.
        """
        path = self.path_for(digest)
        try:
            return await anyio.to_thread.run_sync(path.read_bytes)
        except FileNotFoundError as exc:
            raise PermanentError(f"blob {digest} is gone") from exc
        except OSError as exc:
            raise PermanentError(f"cannot read blob {digest}: {exc}") from exc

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
        if await anyio.to_thread.run_sync(target.is_file):
            # A blob written before this rule may still be 0644: re-uploading the same
            # bytes is the only write that touches it, so tighten it here.
            await anyio.to_thread.run_sync(ensure_private_file, target)
        else:
            await anyio.to_thread.run_sync(self._write, target, data)
        return digest

    async def delete(self, digest: str) -> bool:
        """Remove one blob; an absent blob is already deleted, not an error.

        A document is addressed by the hash of its bytes, so deleting the document must
        delete those bytes too: a blob left behind is the same scan still on disk after
        the index forgot it. The return value says whether a file was actually removed,
        which makes a repeated cleanup a no-op instead of a failure.
        """
        path = self.path_for(digest)
        try:
            return await anyio.to_thread.run_sync(self._unlink, path)
        except OSError as exc:
            raise PermanentError(f"cannot delete blob {digest}: {exc}") from exc

    def _unlink(self, path: Path) -> bool:
        try:
            path.unlink()
        except FileNotFoundError:
            return False
        return True

    def _write(self, target: Path, data: bytes) -> None:
        """Write beside the target, fsync, then rename: a reader never sees a partial blob."""
        ensure_private_dir(self.root)
        ensure_private_dir(target.parent)
        temporary = target.parent / f".{target.name}.{os.getpid()}.tmp"
        try:
            with open_private(temporary, "wb") as file:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
            # The temp file is already 0600, so the rename cannot widen the blob's mode.
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)


# The name the upload use case uses; `BlobStore` is the same thing for page bytes.
UploadStore = BlobStore


@runtime_checkable
class PageCacheStore(Protocol):
    """Rendered pages, addressed by source hash, index and long side.

    `get` returns None on a miss. `put` replaces the page at that address. `delete_document`
    removes every page of one source and returns the count; a missing source is 0 and
    another source keeps its pages.
    """

    async def get(self, digest: str, index: int, side: int) -> bytes | None: ...

    async def put(self, digest: str, index: int, side: int, data: bytes) -> None: ...

    async def delete_document(self, digest: str) -> int: ...


class _PageEntry(NamedTuple):
    """What the cache knows about one page without asking the disk again."""

    size: int
    mtime: float


class PageCache:
    """Rendered pages on disk, bounded by total size and evicted by last use.

    A page is addressed by the source hash, its index and the long side, so a second
    viewer opening the same citation is a file read, not a rasterisation. The cache never
    raises on a miss or an unreadable file: a broken cache is still a miss.

    Size and last-use time live in an index: it is read from the directory once, on
    construction, and then kept current by `get`, `put` and `delete_document`. A save is
    therefore one file write plus one eviction pass over the index, not a recursive walk
    with a `stat()` per cached page. A restart rebuilds the same index from the disk: a
    page's mtime is its last use, so the LRU order survives the process too.
    """

    def __init__(
        self,
        root: str | Path = DEFAULT_PAGE_CACHE_ROOT,
        *,
        max_bytes: int = MAX_PAGE_CACHE_BYTES,
    ) -> None:
        self.root = Path(root).expanduser()
        self.max_bytes = max_bytes
        self._lock = threading.Lock()
        self._entries: dict[Path, _PageEntry] = self._scan()
        # Running total, so `put` does not sum the whole index on every page (PERF-11).
        self._total = sum(entry.size for entry in self._entries.values())

    def _scan(self) -> dict[Path, _PageEntry]:
        """Read the whole cache once; every later write updates the result in memory."""
        entries: dict[Path, _PageEntry] = {}
        if not self.root.exists():
            return entries
        for path in self.root.rglob("*.webp"):
            try:
                stat = path.stat()
            except OSError:
                continue
            entries[path] = _PageEntry(stat.st_size, stat.st_mtime)
        return entries

    def path_for(self, digest: str, index: int, side: int) -> Path:
        if not _SHA256_RE.fullmatch(digest):
            raise ConfigError(f"not a sha256 digest: {digest!r}")
        if index < 0:
            raise ConfigError(f"page index must be >= 0, got {index}")
        return self.root / digest[:2] / f"{digest}-{index}-{side}.webp"

    async def get(self, digest: str, index: int, side: int) -> bytes | None:
        path = self.path_for(digest, index, side)
        try:
            data = await anyio.to_thread.run_sync(path.read_bytes)
        except FileNotFoundError:
            # Somebody removed the page behind the cache's back: forget it rather than
            # let a dead entry keep occupying the byte budget.
            await anyio.to_thread.run_sync(self._forget, path)
            return None
        except OSError:
            return None
        await anyio.to_thread.run_sync(self._touch, path)
        return data

    async def put(self, digest: str, index: int, side: int, data: bytes) -> None:
        path = self.path_for(digest, index, side)
        await anyio.to_thread.run_sync(self._write, path, data)
        await anyio.to_thread.run_sync(self._evict)

    async def delete_document(self, digest: str) -> int:
        """Drop every rendered page of one source, across indexes and long sides.

        The cache is addressed by the source hash, not by the document id, so this is
        the only key that can find all of a document's rasters. A missing directory is
        an empty cache, not an error; the count lets a caller log what it scrubbed.
        """
        folder = self.path_for(digest, 0, 0).parent
        return await anyio.to_thread.run_sync(self._delete_document, folder, digest)

    def _delete_document(self, folder: Path, digest: str) -> int:
        removed = 0
        for path in folder.glob(f"{digest}-*.webp"):
            try:
                path.unlink()
            except FileNotFoundError:
                self._forget(path)
                continue
            except OSError:
                continue
            self._forget(path)
            removed += 1
        return removed

    def _touch(self, path: Path) -> None:
        """Move a page to the newest end of the LRU order, on disk and in the index."""
        try:
            os.utime(path, None)
            stat = path.stat()
        except OSError:
            return
        with self._lock:
            # Preserve access order when the filesystem gives two operations the same mtime.
            self._entries.pop(path, None)
            self._entries[path] = _PageEntry(stat.st_size, stat.st_mtime)

    def _remember(self, path: Path) -> None:
        try:
            stat = path.stat()
        except OSError:
            return
        entry = _PageEntry(stat.st_size, stat.st_mtime)
        with self._lock:
            previous = self._entries.pop(path, None)
            self._entries[path] = entry
            if previous is not None:
                self._total -= previous.size
            self._total += entry.size

    def _forget(self, path: Path) -> None:
        with self._lock:
            previous = self._entries.pop(path, None)
            if previous is not None:
                self._total -= previous.size

    def _write(self, target: Path, data: bytes) -> None:
        ensure_private_dir(self.root)
        ensure_private_dir(target.parent)
        temporary = target.parent / f".{target.name}.{os.getpid()}.tmp"
        try:
            with open_private(temporary, "wb") as file:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
            # The temp file is already 0600, so the rename cannot widen the cached page.
            os.replace(temporary, target)
            self._remember(target)
        finally:
            temporary.unlink(missing_ok=True)

    def _evict(self) -> None:
        """Drop least recently opened files until the cache fits its ceiling.

        The total and the order come from the index, so this is one pass over the pages
        the cache knows about, with no directory walk and no extra `stat()` per page.
        """
        with self._lock:
            total = self._total
            if total <= self.max_bytes:
                return
            # Stable sort keeps the in-memory access order for equal mtimes.
            victims = sorted(self._entries.items(), key=lambda item: item[1].mtime)
        for path, entry in victims:
            if total <= self.max_bytes:
                break
            try:
                path.unlink()
            except OSError as exc:
                # Already gone counts as evicted; any other failure leaves it on disk.
                if not isinstance(exc, FileNotFoundError):
                    continue
            self._forget(path)
            total -= entry.size


__all__ = [
    "DEFAULT_PAGE_CACHE_ROOT",
    "DEFAULT_UPLOADS_ROOT",
    "MAX_NAME_CHARS",
    "MAX_PAGE_CACHE_BYTES",
    "MAX_UPLOAD_BYTES",
    "PAGE_DPI",
    "UPLOAD_MEDIA_TYPES",
    "UPLOAD_URI_PREFIX",
    "BlobStorage",
    "BlobStore",
    "PageCache",
    "PageCacheStore",
    "UploadStore",
    "safe_name",
    "sniff_media_type",
]
