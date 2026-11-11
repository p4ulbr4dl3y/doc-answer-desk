"""Security bounds apply to untrusted OOXML, not just valid office files."""

import io
import zipfile

import pytest
from ocrrag_core import PermanentError, UnsupportedFormat
from ocrrag_lib_office.security import check_zip_bomb


def test_zip_bomb_ratio_is_rejected() -> None:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("document.xml", b"0" * (2 * 1024 * 1024))
    with pytest.raises(PermanentError, match="zip bomb"):
        check_zip_bomb(data.getvalue())


def test_archive_entry_limit_and_invalid_zip() -> None:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for i in range(1001):
            archive.writestr(f"{i}.xml", b"")
    with pytest.raises(PermanentError, match="entries limit"):
        check_zip_bomb(data.getvalue())
    with pytest.raises(UnsupportedFormat, match="invalid zip"):
        check_zip_bomb(b"not a zip")


def test_docx_revisions_are_accounted_and_deleted_text_is_not_emitted() -> None:
    from docx import Document
    from docx.oxml import OxmlElement
    from ocrrag_lib_office import parse_docx
    from ocrrag_lib_office.fidelity import FidelityReport

    doc = Document()
    paragraph = doc.add_paragraph("before ")
    deleted = OxmlElement("w:del")
    removed_run = OxmlElement("w:r")
    removed_text = OxmlElement("w:t")
    removed_text.text = "secret removed"
    removed_run.append(removed_text)
    deleted.append(removed_run)
    paragraph._p.append(deleted)
    inserted = OxmlElement("w:ins")
    added_run = OxmlElement("w:r")
    added_text = OxmlElement("w:t")
    added_text.text = "kept"
    added_run.append(added_text)
    inserted.append(added_run)
    paragraph._p.append(inserted)
    buf = io.BytesIO()
    doc.save(buf)
    report = FidelityReport()
    pages = parse_docx(buf.getvalue(), "id", report=report)
    text = " ".join(block.text for page in pages for block in page.blocks)
    assert "before kept" in text
    assert "secret removed" not in text
    assert report.dropped_revisions == 2
