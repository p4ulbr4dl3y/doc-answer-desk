"""Byte-signature media-type detection for uploaded and connector files (ADR-0088)."""

from __future__ import annotations

import io
import re
import zipfile
from typing import Final

from ocrrag_core import UnsupportedFormat

_SVG_HEAD_RE: Final = re.compile(r"<svg[\s>]|<!doctype\s+svg", re.IGNORECASE)
_HTML_HEAD_RE: Final = re.compile(r"^\s*(?:<!doctype\s+html|<html[\s>])", re.IGNORECASE)


def _classify_text_media_type(
    sample: str,
    hint: str,
    allowed: tuple[str, ...],
) -> str:
    if _SVG_HEAD_RE.search(sample[:2048]):
        raise UnsupportedFormat(
            f"SVG vector graphics are not supported; file must be one of {', '.join(allowed)}"
        )
    hint_lower = hint.lower().strip()
    if hint_lower.endswith(".svg") or hint_lower == "image/svg+xml":
        raise UnsupportedFormat(
            f"SVG vector graphics are not supported; file must be one of {', '.join(allowed)}"
        )
    if hint_lower.endswith(".csv") or hint_lower in ("text/csv", "text/x-csv", "csv"):
        return "text/csv"
    if hint_lower.endswith((".md", ".markdown")) or hint_lower in (
        "text/markdown",
        "text/x-markdown",
        "markdown",
    ):
        return "text/markdown"
    if (
        hint_lower.endswith((".html", ".htm"))
        or hint_lower in ("text/html", "application/xhtml+xml", "html")
        or _HTML_HEAD_RE.match(sample[:1024])
    ):
        return "text/html"
    if hint_lower.endswith(".txt") or hint_lower in ("text/plain", "txt") or not hint:
        return "text/plain"
    return ""


def _decode_unicode_bom_text(data: bytes) -> str | None:
    boms: tuple[tuple[bytes, str, int], ...] = (
        (b"\xff\xfe\x00\x00", "utf-32-le", 4),
        (b"\x00\x00\xfe\xff", "utf-32-be", 4),
        (b"\xff\xfe", "utf-16-le", 2),
        (b"\xfe\xff", "utf-16-be", 2),
    )
    for prefix, enc, offset in boms:
        if data.startswith(prefix) and len(data) > offset:
            try:
                decoded = data[offset : offset + 4096].decode(enc)
            except UnicodeDecodeError:
                return None
            if any(
                ("\x00" <= ch < "\x20" and ch not in "\r\n\t\f") or ch == "\x7f" for ch in decoded
            ):
                return None
            return decoded
    return None


def _dominant_frac(buf: bytes) -> float:
    if not buf:
        return 0.0
    counts = [0] * 256
    for byte in buf:
        counts[byte] += 1
    return max(counts) / len(buf)


_STRIPE_HIGH_BYTES: Final = frozenset({0x00, 0x04, 0x05})


def _has_ru_latin_majority(text: str) -> bool:
    sample = text[:2048]
    if not sample.strip():
        return False
    ok = sum(
        1
        for ch in sample
        if ch in "\r\n\t\f"
        or " " <= ch <= "\u00ff"
        or "\u0400" <= ch <= "\u05ff"
        or ch in "\u2013\u2014\u2018\u2019\u201c\u201d\u2116\u20ac"
    )
    return ok / len(sample) >= 0.70


def _decode_nul_stripe_text(data: bytes) -> str | None:
    """Decode BOM-less UTF-16/32 text by NUL-stripe parity (csv/txt chain)."""
    if len(data) < 4:
        return None
    probe = data[:4096]
    half = len(probe) // 2
    quarter = len(probe) // 4
    codecs: list[str] = []
    if len(data) % 4 == 0 and quarter > 0:
        pos3 = sum(1 for idx in range(3, len(probe), 4) if probe[idx] == 0) / quarter
        pos0 = sum(1 for idx in range(0, len(probe), 4) if probe[idx] == 0) / quarter
        if pos3 >= 0.30 and pos0 <= 0.05:
            codecs.append("utf-32-le")
        elif pos0 >= 0.30 and pos3 <= 0.05:
            codecs.append("utf-32-be")
    if half > 0:
        even, odd = probe[0::2], probe[1::2]
        even_nuls = sum(1 for byte in even if byte == 0) / len(even)
        odd_nuls = sum(1 for byte in odd if byte == 0) / len(odd)
        if _dominant_frac(odd) >= 0.30 and even_nuls <= 0.05:
            odd_high = sum(1 for byte in odd if byte in _STRIPE_HIGH_BYTES) / len(odd)
            if odd_high >= 0.30:
                codecs.append("utf-16-le")
        elif _dominant_frac(even) >= 0.30 and odd_nuls <= 0.05:
            even_high = sum(1 for byte in even if byte in _STRIPE_HIGH_BYTES) / len(even)
            if even_high >= 0.30:
                codecs.append("utf-16-be")
    for enc in codecs:
        try:
            decoded = data[:4096].decode(enc)
        except UnicodeDecodeError:
            continue
        if any(("\x00" <= ch < "\x20" and ch not in "\r\n\t\f") or ch == "\x7f" for ch in decoded):
            continue
        if decoded.strip() and _has_ru_latin_majority(decoded):
            return decoded
    return None


def sniff_bytes(data: bytes, hint: str, allowed: tuple[str, ...]) -> str:
    """Resolve media type from magic bytes and text encoding, never trusting suffix alone."""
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
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if (
        len(data) >= 12
        and data[4:8] == b"ftyp"
        and data[8:12]
        in (
            b"heic",
            b"heix",
            b"hevc",
            b"hevx",
            b"mif1",
            b"msf1",
        )
    ):
        raise UnsupportedFormat(
            f"HEIC/HEIF images are not supported; file must be one of {', '.join(allowed)}"
        )
    if data.startswith(b"AT&TFORM"):
        raise UnsupportedFormat(
            f"DJVU documents are not supported; file must be one of {', '.join(allowed)}"
        )
    if data.startswith(b"{\\rtf"):
        raise UnsupportedFormat(
            f"RTF documents are not supported; file must be one of {', '.join(allowed)}"
        )
    if data.startswith(b"PK\x03\x04"):
        zip_mime = b""
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                names = zf.namelist()
                if any(name.startswith("word/") for name in names):
                    return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                if any(name.startswith("xl/") for name in names):
                    return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                if any(name.startswith("ppt/") for name in names):
                    return (
                        "application/vnd.openxmlformats-officedocument.presentationml.presentation"
                    )
                if "mimetype" in names:
                    zip_mime = zf.read("mimetype")[:96]
        except (zipfile.BadZipFile, OSError, KeyError):
            names = ()
        if b"opendocument" in zip_mime:
            raise UnsupportedFormat(
                f"OpenDocument (ODT/ODS/ODP) is not supported; file must be one of "
                f"{', '.join(allowed)}"
            )
        if b"epub+zip" in zip_mime:
            raise UnsupportedFormat(
                f"EPUB is not supported; file must be one of {', '.join(allowed)}"
            )
        raise UnsupportedFormat(
            f"file must be one of {', '.join(allowed)}: "
            "zip archive contains none of word/, xl/, ppt/"
        )

    bom_sample = _decode_unicode_bom_text(data)
    if bom_sample is not None:
        matched = _classify_text_media_type(bom_sample, hint, allowed)
        if matched:
            return matched

    if b"\x00" in data:
        stripe_sample = _decode_nul_stripe_text(data)
        if stripe_sample is not None:
            matched = _classify_text_media_type(stripe_sample, hint, allowed)
            if matched:
                return matched

    if b"\x00" not in data:
        sample_text: str | None = None
        if not data and hint:
            sample_text = ""
        elif data:
            try:
                sample_text = data.decode("utf-8")[:4096]
            except UnicodeDecodeError:
                hint_check = hint.lower().strip()
                has_text_hint = hint_check.endswith(
                    (".csv", ".md", ".markdown", ".html", ".htm", ".txt")
                ) or hint_check.startswith("text/")
                has_ctrl = any(
                    (b < 0x20 and b not in (9, 10, 12, 13)) or b == 0x7F for b in data[:4096]
                )
                if has_text_hint and not has_ctrl:
                    sample_text = data[:4096].decode("latin-1")
        if sample_text is not None:
            matched = _classify_text_media_type(sample_text, hint, allowed)
            if matched:
                return matched
    raise UnsupportedFormat(
        f"file must be one of {', '.join(allowed)}: the signature matched none of them"
    )
