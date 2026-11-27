"""Upload staging: signature checks, safe names, content-addressed blobs."""

from __future__ import annotations

import hashlib
import io
import os
import zipfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from ocrrag_core import ConfigError, PermanentError, UnsupportedFormat
from ocrrag_core.conformance import check_blob_store, check_page_cache
from ocrrag_lib_fsutil import modes_enforced, open_private
from ocrrag_lib_storage import BlobStore, PageCache, UploadStore, safe_name, sniff_media_type
from ocrrag_lib_storage import uploads as uploads_module

# Windows has no POSIX permission bits (ACLs decide): these tests assert what the
# platform cannot hold, so they run where the modes are real.
POSIX_MODES = pytest.mark.skipif(
    not modes_enforced(), reason="POSIX permission bits are not enforced on Windows"
)

PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n"
PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF"
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 "
TIFF_LE = b"II*\x00\x08\x00\x00\x00"
TIFF_BE = b"MM\x00*\x00\x00\x00\x08"
BMP = b"BM\x36\x00\x00\x00"


@pytest.fixture
def leaky_umask() -> Iterator[None]:
    """`open` would create a 0644 file here; the mode must come from the writer."""
    previous = os.umask(0o022)
    try:
        yield
    finally:
        os.umask(previous)


def _mode(path: Path) -> int:
    return path.stat().st_mode & 0o777


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (PDF, "application/pdf"),
        (PNG, "image/png"),
        (JPEG, "image/jpeg"),
        (WEBP, "image/webp"),
        (TIFF_LE, "image/tiff"),
        (TIFF_BE, "image/tiff"),
        (BMP, "image/bmp"),
    ],
)
def test_the_media_type_comes_from_the_signature(data: bytes, expected: str) -> None:
    assert sniff_media_type(data) == expected


def test_a_zip_named_pdf_is_rejected() -> None:
    with pytest.raises(UnsupportedFormat, match="application/pdf"):
        sniff_media_type(b"PK\x03\x04not a pdf")


def test_office_and_text_sniffing() -> None:
    docx_buf = io.BytesIO()
    with zipfile.ZipFile(docx_buf, "w") as zf:
        zf.writestr("word/document.xml", "<xml/>")
    docx_bytes = docx_buf.getvalue()
    assert (
        sniff_media_type(docx_bytes)
        == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )

    xlsx_buf = io.BytesIO()
    with zipfile.ZipFile(xlsx_buf, "w") as zf:
        zf.writestr("xl/workbook.xml", "<xml/>")
    xlsx_bytes = xlsx_buf.getvalue()
    assert (
        sniff_media_type(xlsx_bytes)
        == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )

    other_zip_buf = io.BytesIO()
    with zipfile.ZipFile(other_zip_buf, "w") as zf:
        zf.writestr("data/file.bin", "content")
    with pytest.raises(UnsupportedFormat):
        sniff_media_type(other_zip_buf.getvalue())

    assert sniff_media_type(b"col1,col2\n1,2", hint="table.csv") == "text/csv"
    assert sniff_media_type(b"# Header\nText", hint="doc.md") == "text/markdown"
    assert sniff_media_type(b"Just plain text", hint="file.txt") == "text/plain"
    assert sniff_media_type(b"Just plain text") == "text/plain"
    with pytest.raises(UnsupportedFormat):
        sniff_media_type(b"\x00\x01\x02binary")


def test_safe_name_keeps_one_component() -> None:
    assert safe_name("C:\\scans\\act.pdf") == "act.pdf"
    assert safe_name("/home/user/акт\n2024.pdf") == "акт2024.pdf"
    assert safe_name("   ") == "document"


async def test_put_is_content_addressed_and_idempotent(tmp_path: Path) -> None:
    store = UploadStore(tmp_path)
    digest = hashlib.sha256(PDF).hexdigest()

    assert await store.put(PDF) == digest
    assert store.path_for(digest).read_bytes() == PDF
    assert await store.put(PDF) == digest, "the same bytes keep one address"
    assert await store.read(digest) == PDF


def test_a_foreign_digest_cannot_choose_a_path(tmp_path: Path) -> None:
    store = UploadStore(tmp_path)
    with pytest.raises(ConfigError, match="sha256"):
        store.path_for("../etc/passwd")


async def test_an_empty_upload_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="empty"):
        await UploadStore(tmp_path).put(b"")


async def test_the_size_limit_is_enforced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(uploads_module, "MAX_UPLOAD_BYTES", 4)
    with pytest.raises(ConfigError, match="at most 4"):
        await UploadStore(tmp_path).put(b"%PDF-1.7")


async def test_a_missing_blob_is_a_dead_end_not_a_retry(tmp_path: Path) -> None:
    with pytest.raises(PermanentError, match="gone"):
        await BlobStore(tmp_path).read("a" * 64)


async def test_deleting_a_blob_is_idempotent(tmp_path: Path) -> None:
    store = BlobStore(tmp_path)
    digest = await store.put(PDF)

    assert await store.delete(digest) is True
    assert not store.path_for(digest).exists()
    assert await store.delete(digest) is False, "an absent blob is already deleted"
    with pytest.raises(PermanentError, match="gone"):
        await store.read(digest)


async def test_a_page_cache_miss_is_none_not_an_error(tmp_path: Path) -> None:
    assert await PageCache(tmp_path).get("a" * 64, 0, 1600) is None


async def test_deleting_a_document_removes_only_its_pages(tmp_path: Path) -> None:
    cache = PageCache(tmp_path)
    first, second = "a" * 64, "b" * 64
    await cache.put(first, 0, 800, b"first-0")
    await cache.put(first, 1, 1600, b"first-1")
    await cache.put(second, 0, 800, b"second-0")

    assert await cache.delete_document(first) == 2
    assert await cache.get(first, 0, 800) is None
    assert await cache.get(first, 1, 1600) is None
    assert await cache.get(second, 0, 800) == b"second-0", "another document keeps its pages"
    assert await cache.delete_document(first) == 0, "a repeated cleanup is a no-op"
    assert await PageCache(tmp_path / "missing").delete_document(first) == 0


async def test_a_page_cache_addresses_a_page_by_hash_index_and_side(tmp_path: Path) -> None:
    cache = PageCache(tmp_path)
    digest = "a" * 64

    await cache.put(digest, 3, 800, b"webp")

    path = tmp_path / "aa" / f"{digest}-3-800.webp"
    assert path.read_bytes() == b"webp"
    assert await cache.get(digest, 3, 800) == b"webp"
    assert await cache.get(digest, 3, 1600) is None, "another side is another raster"


async def test_the_cache_evicts_least_recently_opened_pages(tmp_path: Path) -> None:
    cache = PageCache(tmp_path, max_bytes=10)
    digest = "b" * 64

    await cache.put(digest, 0, 100, b"12345")
    await cache.put(digest, 1, 100, b"123456")

    assert await cache.get(digest, 0, 100) is None
    assert await cache.get(digest, 1, 100) == b"123456"


async def test_eviction_drops_the_page_not_opened_recently(tmp_path: Path) -> None:
    cache = PageCache(tmp_path, max_bytes=10)
    digest = "e" * 64

    await cache.put(digest, 1, 100, b"12345")
    await cache.put(digest, 0, 100, b"12345")
    assert await cache.get(digest, 0, 100) == b"12345", "page 0 is now the newest"

    await cache.put(digest, 2, 100, b"12345")

    assert await cache.get(digest, 1, 100) is None, "the untouched page goes first"
    assert await cache.get(digest, 0, 100) == b"12345"
    assert await cache.get(digest, 2, 100) == b"12345"


async def test_eviction_preserves_access_order_when_file_mtimes_tie(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original_stat = Path.stat

    def tied_mtime(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        result = original_stat(path, follow_symlinks=follow_symlinks)
        if path.suffix != ".webp":
            return result
        values = list(result)
        values[8] = 1_000_000
        return os.stat_result(values)

    monkeypatch.setattr(Path, "stat", tied_mtime)
    cache = PageCache(tmp_path, max_bytes=10)
    digest = "f" * 64
    await cache.put(digest, 1, 100, b"12345")
    await cache.put(digest, 0, 100, b"12345")
    assert await cache.get(digest, 1, 100) == b"12345"
    await cache.put(digest, 2, 100, b"12345")

    assert await cache.get(digest, 0, 100) is None
    assert await cache.get(digest, 1, 100) == b"12345"
    assert await cache.get(digest, 2, 100) == b"12345"


async def test_saving_a_page_does_not_walk_the_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = PageCache(tmp_path)
    digest = "d" * 64
    await cache.put(digest, 0, 100, b"first")

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("a page save must not scan the cache directory")

    monkeypatch.setattr(Path, "rglob", forbidden)
    monkeypatch.setattr(os, "scandir", forbidden)

    await cache.put(digest, 1, 100, b"second")

    assert await cache.get(digest, 1, 100) == b"second"
    assert await cache.get(digest, 0, 100) == b"first"


async def test_a_new_instance_restores_sizes_and_lru_order(tmp_path: Path) -> None:
    digest = "c" * 64
    cache = PageCache(tmp_path, max_bytes=20)
    await cache.put(digest, 0, 100, b"123456")
    await cache.put(digest, 1, 100, b"123456")
    # Simulate last use across a restart: the rebuild reads these mtimes, not the order
    # the files were created in, so page 0 is newer than page 1.
    os.utime(cache.path_for(digest, 0, 100), (2_000_000, 2_000_000))
    os.utime(cache.path_for(digest, 1, 100), (1_000_000, 1_000_000))

    restarted = PageCache(tmp_path, max_bytes=20)
    await restarted.put(digest, 2, 100, b"x" * 12)

    assert await restarted.get(digest, 1, 100) is None, "the restored index knows both sizes"
    assert await restarted.get(digest, 0, 100) == b"123456", "and keeps the newest page"
    assert await restarted.get(digest, 2, 100) == b"x" * 12


async def test_a_page_removed_behind_the_cache_is_a_miss(tmp_path: Path) -> None:
    cache = PageCache(tmp_path)
    digest = "f" * 64
    await cache.put(digest, 0, 100, b"data")

    cache.path_for(digest, 0, 100).unlink()

    assert await cache.get(digest, 0, 100) is None
    await cache.put(digest, 1, 100, b"next")
    assert await cache.get(digest, 1, 100) == b"next"


@POSIX_MODES
async def test_an_uploaded_blob_and_its_directory_are_owner_only(
    tmp_path: Path, leaky_umask: None
) -> None:
    store = UploadStore(tmp_path / "uploads")
    digest = await store.put(PDF)

    assert _mode(store.path_for(digest)) == 0o600
    assert _mode(tmp_path / "uploads") == 0o700
    assert _mode(store.path_for(digest).parent) == 0o700


@POSIX_MODES
async def test_rewriting_a_page_tightens_its_mode(tmp_path: Path, leaky_umask: None) -> None:
    cache = PageCache(tmp_path / "cache")
    digest = "a" * 64
    await cache.put(digest, 0, 1600, b"first")
    path = cache.path_for(digest, 0, 1600)
    os.chmod(path, 0o644)

    await cache.put(digest, 0, 1600, b"second")

    assert _mode(path) == 0o600, "an existing 0644 page must not stay world-readable"
    assert path.read_bytes() == b"second"


@POSIX_MODES
async def test_reuploading_a_permissive_blob_tightens_it(tmp_path: Path, leaky_umask: None) -> None:
    store = UploadStore(tmp_path / "uploads")
    digest = await store.put(PDF)
    path = store.path_for(digest)
    os.chmod(path, 0o644)

    assert await store.put(PDF) == digest

    assert _mode(path) == 0o600, "an existing 0644 blob must not stay world-readable"


@POSIX_MODES
def test_replace_keeps_the_temporary_files_private_mode(tmp_path: Path, leaky_umask: None) -> None:
    target = tmp_path / "blob"
    target.write_bytes(b"old")
    os.chmod(target, 0o644)
    temporary = tmp_path / "blob.tmp"
    with open_private(temporary, "wb") as handle:
        handle.write(b"new")

    os.replace(temporary, target)

    assert _mode(target) == 0o600


async def test_blob_store_conforms(tmp_path: Path) -> None:
    await check_blob_store(BlobStore(tmp_path))


async def test_page_cache_conforms(tmp_path: Path) -> None:
    await check_page_cache(PageCache(tmp_path))


class _SingleSlotBlobStore:
    """A blob store with one address: the second upload replaces the first."""

    def __init__(self) -> None:
        self._data = b""

    async def read(self, digest: str) -> bytes:
        del digest
        if not self._data:
            raise PermanentError("gone")
        return self._data

    async def put(self, data: bytes) -> str:
        self._data = data
        return hashlib.sha256(data).hexdigest()

    async def delete(self, digest: str) -> bool:
        del digest
        had_data = bool(self._data)
        self._data = b""
        return had_data


class _AlwaysReportsDeleteBlobStore:
    """A delete that claims a removal every time, so a retry cannot be detected."""

    def __init__(self, root: Path) -> None:
        self._inner = BlobStore(root)

    async def read(self, digest: str) -> bytes:
        return await self._inner.read(digest)

    async def put(self, data: bytes) -> str:
        return await self._inner.put(data)

    async def delete(self, digest: str) -> bool:
        await self._inner.delete(digest)
        return True


class _FirstWriteWinsPageCache:
    """A redraw is ignored: the viewer keeps the page that was replaced."""

    def __init__(self, root: Path) -> None:
        self._inner = PageCache(root)

    async def get(self, digest: str, index: int, side: int) -> bytes | None:
        return await self._inner.get(digest, index, side)

    async def put(self, digest: str, index: int, side: int, data: bytes) -> None:
        if await self._inner.get(digest, index, side) is None:
            await self._inner.put(digest, index, side, data)

    async def delete_document(self, digest: str) -> int:
        return await self._inner.delete_document(digest)


class _LeakyPageCache:
    """delete_document clears the whole cache instead of one document's pages."""

    def __init__(self) -> None:
        self._pages: dict[tuple[str, int, int], bytes] = {}

    async def get(self, digest: str, index: int, side: int) -> bytes | None:
        return self._pages.get((digest, index, side))

    async def put(self, digest: str, index: int, side: int, data: bytes) -> None:
        self._pages[(digest, index, side)] = data

    async def delete_document(self, digest: str) -> int:
        removed = sum(1 for key in self._pages if key[0] == digest)
        self._pages.clear()
        return removed


class _SilentDeletePageCache:
    """delete_document returns None: the caller cannot log what it scrubbed."""

    def __init__(self) -> None:
        self._pages: dict[tuple[str, int, int], bytes] = {}

    async def get(self, digest: str, index: int, side: int) -> bytes | None:
        return self._pages.get((digest, index, side))

    async def put(self, digest: str, index: int, side: int, data: bytes) -> None:
        self._pages[(digest, index, side)] = data

    async def delete_document(self, digest: str) -> None:
        del digest


async def test_blob_conformance_catches_an_overwritten_address() -> None:
    with pytest.raises(AssertionError, match="overwrite the first blob"):
        await check_blob_store(_SingleSlotBlobStore())


async def test_blob_conformance_catches_a_delete_that_is_not_idempotent(tmp_path: Path) -> None:
    with pytest.raises(AssertionError, match="repeated delete"):
        await check_blob_store(_AlwaysReportsDeleteBlobStore(tmp_path))


async def test_page_cache_conformance_catches_a_lost_redraw(tmp_path: Path) -> None:
    with pytest.raises(AssertionError, match="replace the page"):
        await check_page_cache(_FirstWriteWinsPageCache(tmp_path))


async def test_page_cache_conformance_catches_a_leaked_document() -> None:
    with pytest.raises(AssertionError, match="leaked another document"):
        await check_page_cache(_LeakyPageCache())


async def test_page_cache_conformance_catches_a_silent_delete() -> None:
    with pytest.raises(AssertionError, match="number of pages"):
        await check_page_cache(_SilentDeletePageCache())
