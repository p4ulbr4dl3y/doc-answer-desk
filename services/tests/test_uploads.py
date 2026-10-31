"""Upload staging: signature checks, safe names, content-addressed blobs."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from ocrrag_core import ConfigError, PermanentError, UnsupportedFormat
from ocrrag_services import UploadStore, safe_name, sniff_media_type
from ocrrag_services import uploads as uploads_module

PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n"
PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF"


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
    with pytest.raises(PermanentError, match="upload the file again"):
        await UploadStore(tmp_path).read("a" * 64)
