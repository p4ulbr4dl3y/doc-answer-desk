"""Deterministic text encoding detector: UTF-8/16/32 BOM, UTF-16 parity, CP1251, KOI8-R, Latin-1."""

from __future__ import annotations

from typing import Final

from .fidelity import FidelityReport

_RU_COMMON_BIGRAMS: Final[frozenset[str]] = frozenset(
    {
        "ст",
        "но",
        "то",
        "на",
        "ен",
        "ов",
        "ни",
        "ра",
        "во",
        "ко",
        "пр",
        "по",
        "ор",
        "ли",
        "ре",
        "ос",
        "го",
        "ер",
        "от",
        "ан",
        "ал",
        "та",
        "не",
        "ел",
        "ка",
        "ве",
        "ет",
        "ис",
        "ро",
        "ва",
    }
)


def _is_cyrillic_lower(ch: str) -> bool:
    return ("а" <= ch <= "я") or ch == "ё"


def _is_cyrillic_upper(ch: str) -> bool:
    return ("А" <= ch <= "Я") or ch == "Ё"


def _score_cyrillic(text: str) -> float:
    """Plausibility score for single-byte Russian encodings (CP1251 vs KOI8-R).

    In CP1251 `0xE0..0xFF` are lowercase `а..я`, whereas in KOI8-R `0xE0..0xFF` are
    uppercase `Ю..Ъ` and `0x80..0xBF` are box-drawing characters. Decoding CP1251 bytes as
    KOI8-R therefore produces ALL-CAPS scrambled consonants or box-drawing symbols, and
    vice versa. Scoring lowercase balance, common Russian bigrams, and box-drawing penalties
    separates the two cleanly without external model weights.
    """
    sample = text[:8192]
    lower = sum(1 for ch in sample if _is_cyrillic_lower(ch))
    upper = sum(1 for ch in sample if _is_cyrillic_upper(ch))
    total_cyr = lower + upper
    if total_cyr == 0:
        return -1.0

    box_penalty = sum(1 for ch in sample if "\u2500" <= ch <= "\u259f") * 4.0
    ctrl_penalty = (
        sum(1 for ch in sample if ("\x00" <= ch < "\x20" and ch not in "\r\n\t") or ch == "\x7f")
        * 6.0
    )

    folded = sample.lower()
    bigrams = sum(
        1 for idx in range(len(folded) - 1) if folded[idx : idx + 2] in _RU_COMMON_BIGRAMS
    )
    # Normal prose has more lowercase than uppercase; inverted case is a strong wrong-table sign
    case_bonus = lower * 1.5 - max(0, upper - lower) * 1.2
    return case_bonus + bigrams * 3.0 - box_penalty - ctrl_penalty


def _is_printable_stripe_text(text: str) -> bool:
    """Reject BOM-less UTF-32 guesses decoding to controls or block junk."""
    sample = text[:2048]
    if not sample.strip():
        return False
    for ch in sample:
        if ch in "\r\n\t":
            continue
        if ch < " " or ch == "\x7f":
            return False
        if "\ud800" <= ch <= "\udfff" or "\ufdd0" <= ch <= "\ufdef":
            return False
        if ch in "\ufffe\uffff" or "\u2500" <= ch <= "\u259f":
            return False
    return True


def _try_utf32_without_bom(data: bytes) -> tuple[str, str] | None:
    """Detect BOM-less UTF-32LE / UTF-32BE by 4-byte NUL stripes (before UTF-16!)."""
    if len(data) < 8 or len(data) % 4 != 0:
        return None
    probe = data[:4096]
    quarter = len(probe) // 4
    if quarter == 0:
        return None
    pos_nuls = [
        sum(1 for idx in range(pos, len(probe), 4) if probe[idx] == 0) / quarter for pos in range(4)
    ]
    # LE: byte3 ~always NUL, byte0 data; BE: byte0 ~always NUL, byte3 data
    if pos_nuls[3] >= 0.30 and pos_nuls[0] <= 0.05:
        try:
            text = data.decode("utf-32-le")
        except UnicodeDecodeError:
            return None
        if _is_printable_stripe_text(text) and _has_ru_latin_majority(text):
            return text, "utf-32-le"
        return None
    if pos_nuls[0] >= 0.30 and pos_nuls[3] <= 0.05:
        try:
            text = data.decode("utf-32-be")
        except UnicodeDecodeError:
            return None
        if _is_printable_stripe_text(text) and _has_ru_latin_majority(text):
            return text, "utf-32-be"
        return None
    return None


def _dominant_frac(buf: bytes) -> float:
    """Share of the most frequent byte (low entropy half => UTF-16 stripe)."""
    if not buf:
        return 0.0
    counts = [0] * 256
    for byte in buf:
        counts[byte] += 1
    return max(counts) / len(buf)


_STRIPE_HIGH_BYTES: Final = frozenset({0x00, 0x04, 0x05})


def _stripe_high_frac(buf: bytes) -> float:
    """Share of NUL/Cyrillic-high bytes (U+0000..U+00FF, U+0400..U+05FF halves)."""
    if not buf:
        return 0.0
    return sum(1 for byte in buf if byte in _STRIPE_HIGH_BYTES) / len(buf)


def _has_ru_latin_majority(text: str) -> bool:
    """Decoded stripe guess must stay in Latin/Cyrillic script (reject CJK soup)."""
    sample = text[:2048]
    if not sample.strip():
        return False
    ok = sum(
        1
        for ch in sample
        if ch in "\r\n\t"
        or " " <= ch <= "\u00ff"
        or "\u0400" <= ch <= "\u05ff"
        or ch in "\u2013\u2014\u2018\u2019\u201c\u201d\u2116\u20ac"
    )
    return ok / len(sample) >= 0.70


def _try_utf16_without_bom(data: bytes) -> tuple[str, str] | None:
    """Detect BOM-less UTF-16LE / UTF-16BE by low-entropy half stripes.

    Latin text shows NUL stripes; Cyrillic U+0400..U+04FF shows 0x04 stripes, so the
    rule keys on a dominant byte (>=30%), not on NULs specifically.
    """
    if len(data) < 4 or len(data) % 2 != 0:
        return None
    probe = data[:4096]
    even, odd = probe[0::2], probe[1::2]
    even_nuls = sum(1 for byte in even if byte == 0) / len(even)
    odd_nuls = sum(1 for byte in odd if byte == 0) / len(odd)
    if _dominant_frac(odd) >= 0.30 and even_nuls <= 0.05:
        try:
            text = data.decode("utf-16-le")
        except UnicodeDecodeError:
            return None
        if _stripe_high_frac(odd) >= 0.30 and _has_ru_latin_majority(text):
            return text, "utf-16-le"
        return None
    if _dominant_frac(even) >= 0.30 and odd_nuls <= 0.05:
        try:
            text = data.decode("utf-16-be")
        except UnicodeDecodeError:
            return None
        if _stripe_high_frac(even) >= 0.30 and _has_ru_latin_majority(text):
            return text, "utf-16-be"
        return None
    return None


def decode_text_bytes(
    data: bytes,
    report: FidelityReport | None = None,
) -> tuple[str, str]:
    """Decode raw text bytes and record the resolved encoding in `report` if provided."""
    if not data:
        if report is not None:
            report.encoding = "utf-8"
        return "", "utf-8"

    # 1. Explicit Unicode BOMs (check 4-byte UTF-32 before 2-byte UTF-16!)
    boms: tuple[tuple[bytes, str, int], ...] = (
        (b"\xff\xfe\x00\x00", "utf-32-le", 4),
        (b"\x00\x00\xfe\xff", "utf-32-be", 4),
        (b"\xef\xbb\xbf", "utf-8-sig", 3),
        (b"\xff\xfe", "utf-16-le", 2),
        (b"\xfe\xff", "utf-16-be", 2),
    )
    for prefix, enc_name, strip_len in boms:
        if data.startswith(prefix):
            try:
                text = (
                    data.decode("utf-8-sig")
                    if enc_name == "utf-8-sig"
                    else data[strip_len:].decode(enc_name)
                )
            except UnicodeDecodeError:
                break
            if report is not None:
                report.encoding = enc_name
            return text, enc_name

    # 2. BOM-less UTF-32 (before UTF-16: LE stripes also match the UTF-16 parity test!)
    utf32_guess = _try_utf32_without_bom(data)
    if utf32_guess is not None:
        text, enc_name = utf32_guess
        if report is not None:
            report.encoding = enc_name
        return text, enc_name

    # 3. BOM-less UTF-16
    utf16_guess = _try_utf16_without_bom(data)
    if utf16_guess is not None:
        text, enc_name = utf16_guess
        if report is not None:
            report.encoding = enc_name
        return text, enc_name

    # 4. Strict UTF-8
    if b"\x00" not in data:
        try:
            utf8_text: str | None = data.decode("utf-8")
        except UnicodeDecodeError:
            utf8_text = None
        if utf8_text is not None:
            if report is not None:
                report.encoding = "utf-8"
            return utf8_text, "utf-8"

    # 5. Single-byte Cyrillic (CP1251 vs KOI8-R) vs Latin-1
    if b"\x00" not in data:
        candidates: list[tuple[float, str, str]] = []
        for enc_name in ("cp1251", "koi8-r"):
            try:
                decoded = data.decode(enc_name)
            except UnicodeDecodeError:
                continue
            score = _score_cyrillic(decoded)
            # Gate at 4.0: one or two stray 0xC0..0xFF bytes (e.g. latin-1 `\xe9` ->
            # `й`) must not flip French/German text to CP1251; real Russian prose
            # always carries several lowercase letters and common bigrams.
            if score >= 4.0:
                candidates.append((score, enc_name, decoded))
        if candidates:
            candidates.sort(key=lambda item: item[0], reverse=True)
            _, winner_enc, winner_text = candidates[0]
            if report is not None:
                report.encoding = winner_enc
            return winner_text, winner_enc

        # Check clean printable Latin-1 (no C1 controls 0x80..0x9F)
        if all(b < 0x80 or b >= 0xA0 for b in data[:4096]):
            text = data.decode("latin-1")
            if report is not None:
                report.encoding = "latin-1"
            return text, "latin-1"

        # Fallback CP1251 if decodable at all (e.g., Windows smart quotes 0x80..0x9F)
        try:
            cp1251_text: str | None = data.decode("cp1251")
        except UnicodeDecodeError:
            cp1251_text = None
        if cp1251_text is not None:
            if report is not None:
                report.encoding = "cp1251"
            return cp1251_text, "cp1251"

    # 6. Last resort: lossy UTF-8 replacement, explicitly flagged in warnings
    text = data.decode("utf-8", errors="replace")
    if report is not None:
        report.encoding = "utf-8"
        report.warn("encoding_replacement")
    return text, "utf-8"
