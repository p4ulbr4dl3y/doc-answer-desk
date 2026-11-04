"""Upload staging: signature checks, safe names, content-addressed blobs."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from ocrrag_core import ConfigError, PermanentError, UnsupportedFormat
from ocrrag_lib_storage import BlobStore, PageCache, UploadStore, safe_name, sniff_media_type
from ocrrag_lib_storage import uploads as uploads_module
from ocrrag_lib_storage.private_fs import open_private

PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n"
PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF"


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
    ],
)
def test_the_media_type_comes_from_the_signature(data: bytes, expected: str) -> None:
    assert sniff_media_type(data) == expected


def test_a_zip_named_pdf_is_rejected() -> None:
    with pytest.raises(UnsupportedFormat, match="PDF, PNG or JPEG"):
        sniff_media_type(b"PK\x03\x04not a pdf")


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


async def test_an_uploaded_blob_and_its_directory_are_owner_only(
    tmp_path: Path, leaky_umask: None
) -> None:
    store = UploadStore(tmp_path / "uploads")
    digest = await store.put(PDF)

    assert _mode(store.path_for(digest)) == 0o600
    assert _mode(tmp_path / "uploads") == 0o700
    assert _mode(store.path_for(digest).parent) == 0o700


async def test_rewriting_a_page_tightens_its_mode(tmp_path: Path, leaky_umask: None) -> None:
    cache = PageCache(tmp_path / "cache")
    digest = "a" * 64
    await cache.put(digest, 0, 1600, b"first")
    path = cache.path_for(digest, 0, 1600)
    os.chmod(path, 0o644)

    await cache.put(digest, 0, 1600, b"second")

    assert _mode(path) == 0o600, "an existing 0644 page must not stay world-readable"
    assert path.read_bytes() == b"second"


async def test_reuploading_a_permissive_blob_tightens_it(tmp_path: Path, leaky_umask: None) -> None:
    store = UploadStore(tmp_path / "uploads")
    digest = await store.put(PDF)
    path = store.path_for(digest)
    os.chmod(path, 0o644)

    assert await store.put(PDF) == digest

    assert _mode(path) == 0o600, "an existing 0644 blob must not stay world-readable"


def test_replace_keeps_the_temporary_files_private_mode(tmp_path: Path, leaky_umask: None) -> None:
    target = tmp_path / "blob"
    target.write_bytes(b"old")
    os.chmod(target, 0o644)
    temporary = tmp_path / "blob.tmp"
    with open_private(temporary, "wb") as handle:
        handle.write(b"new")

    os.replace(temporary, target)

    assert _mode(target) == 0o600
