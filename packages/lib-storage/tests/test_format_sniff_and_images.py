"""Tests for extended magic-byte sniffing, explicit unsupported formats, EXIF and alpha images."""

from __future__ import annotations

import io
import zipfile

import pytest
from ocrrag_core import UnsupportedFormat
from ocrrag_lib_storage import image_frames, open_image, sniff_media_type
from PIL import Image, ImageDraw


def test_sniff_gif_pptx_html_utf16_and_cp1251() -> None:
    # Multi-frame GIF
    f1 = Image.new("RGB", (32, 32), "red")
    f2 = Image.new("RGB", (32, 32), "blue")
    gif_buf = io.BytesIO()
    f1.save(gif_buf, format="GIF", save_all=True, append_images=[f2])
    gif_bytes = gif_buf.getvalue()
    assert sniff_media_type(gif_bytes, hint="anim.bin") == "image/gif"
    assert image_frames(gif_bytes) == 2

    # PPTX archive
    pptx_buf = io.BytesIO()
    with zipfile.ZipFile(pptx_buf, "w") as zf:
        zf.writestr("ppt/presentation.xml", b"<p:presentation/>")
    assert (
        sniff_media_type(pptx_buf.getvalue(), hint="deck.pptx")
        == "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    )

    # HTML by doctype and by suffix
    assert sniff_media_type(b"<!DOCTYPE html><html><body>ok</body></html>") == "text/html"
    assert sniff_media_type(b"<p>hello</p>", hint="page.html") == "text/html"

    # UTF-16LE BOM CSV and Markdown
    utf16_csv = b"\xff\xfe" + "a;b\n1;2\n".encode("utf-16-le")
    assert sniff_media_type(utf16_csv, hint="data.csv") == "text/csv"
    utf16_md = b"\xfe\xff" + "# Заголовок\n".encode("utf-16-be")
    assert sniff_media_type(utf16_md, hint="readme.markdown") == "text/markdown"

    # CP1251 Cyrillic text with explicit text hint
    cp1251_txt = "Приказ по предприятию № 12".encode("cp1251")
    assert sniff_media_type(cp1251_txt, hint="order.txt") == "text/plain"


@pytest.mark.parametrize(
    ("payload", "hint", "expected_msg"),
    [
        (b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00", "photo.heic", "HEIC/HEIF"),
        (b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"></svg>', "x.svg", "SVG"),
        (b"AT&TFORM\x00\x00\x00\x10DJVU", "book.djvu", "DJVU"),
        (b"{\\rtf1\\ansi\\deff0 Hello}", "doc.rtf", "RTF"),
    ],
)
def test_explicit_unsupported_formats_name_the_format(
    payload: bytes, hint: str, expected_msg: str
) -> None:
    with pytest.raises(UnsupportedFormat, match=expected_msg):
        sniff_media_type(payload, hint=hint)


def test_explicit_unsupported_zip_formats_odt_and_epub() -> None:
    odt_buf = io.BytesIO()
    with zipfile.ZipFile(odt_buf, "w") as zf:
        zf.writestr("mimetype", b"application/vnd.oasis.opendocument.text")
    with pytest.raises(UnsupportedFormat, match="OpenDocument"):
        sniff_media_type(odt_buf.getvalue(), hint="doc.odt")

    epub_buf = io.BytesIO()
    with zipfile.ZipFile(epub_buf, "w") as zf:
        zf.writestr("mimetype", b"application/epub+zip")
    with pytest.raises(UnsupportedFormat, match="EPUB"):
        sniff_media_type(epub_buf.getvalue(), hint="book.epub")


def test_open_image_applies_exif_transpose_and_white_alpha_background() -> None:
    # 1. RGBA black ink on transparent background must composite onto WHITE (255,255,255)
    rgba = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
    draw = ImageDraw.Draw(rgba)
    draw.rectangle((10, 10, 20, 20), fill=(10, 10, 10, 255))
    png_buf = io.BytesIO()
    rgba.save(png_buf, format="PNG")

    rgb = open_image(png_buf.getvalue())
    assert rgb.mode == "RGB"
    assert rgb.getpixel((0, 0)) == (255, 255, 255)
    assert rgb.getpixel((15, 15)) == (10, 10, 10)

    # 2. JPEG with EXIF Orientation=6 (stored 60x120 -> transposed 120x60)
    raw_jpg = Image.new("RGB", (60, 120), (250, 250, 250))
    exif = Image.Exif()
    exif[0x0112] = 6
    jpg_buf = io.BytesIO()
    raw_jpg.save(jpg_buf, format="JPEG", exif=exif.tobytes())

    oriented = open_image(jpg_buf.getvalue())
    assert oriented.size == (120, 60)
