"""Raster preprocessing: orientation, deskew, autocontrast and adaptive DPI."""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Final

from PIL import Image, ImageOps

THUMB_ORIENT_SIDE: Final[int] = 320
THUMB_DESKEW_SIDE: Final[int] = 360
DARK_INK_THRESHOLD: Final[int] = 185


@dataclass
class PreprocessReport:
    """Recorded image normalizations for `Document.attrs` (ADR-0088)."""

    rotated_deg: int = 0
    deskewed: bool = False
    contrast_stretched: bool = False

    def merge(self, other: PreprocessReport) -> None:
        if other.rotated_deg and not self.rotated_deg:
            self.rotated_deg = other.rotated_deg
        if other.deskewed:
            self.deskewed = True
        if other.contrast_stretched:
            self.contrast_stretched = True

    def to_attrs(self) -> dict[str, str]:
        attrs: dict[str, str] = {}
        if self.rotated_deg:
            attrs["rotated_deg"] = str(self.rotated_deg)
        if self.deskewed:
            attrs["deskewed"] = "1"
        if self.contrast_stretched:
            attrs["contrast_stretched"] = "1"
        return attrs


def adaptive_dpi(
    page_size_pts: tuple[float, float],
    *,
    base_dpi: int = 200,
    max_dpi: int = 300,
) -> int:
    """Scale DPI up for compact pages (A5, receipts, slips) while keeping A4 at `base_dpi`."""
    longest = max(page_size_pts)
    if longest <= 0 or longest >= 540.0 or max_dpi <= base_dpi:
        return base_dpi
    # Linearly scale between 280pt -> max_dpi and 540pt -> base_dpi
    ratio = min(1.0, max(0.0, (540.0 - longest) / (540.0 - 280.0)))
    return round(base_dpi + ratio * (max_dpi - base_dpi))


def _thumbnail_gray(image: Image.Image, max_side: int) -> Image.Image:
    gray = image.convert("L")
    w, h = gray.size
    longest = max(w, h)
    if longest > max_side:
        scale = max_side / longest
        gray = gray.resize(
            (max(8, int(w * scale)), max(8, int(h * scale))), Image.Resampling.BILINEAR
        )
    return gray


def _row_diff_energy(gray: Image.Image) -> float:
    """Sharpness of horizontal text lines: sum of squared adjacent row ink differences."""
    w, h = gray.size
    if h < 4 or w < 4:
        return 0.0
    raw = gray.tobytes()
    row_sums: list[int] = []
    for y in range(h):
        offset = y * w
        ink = sum(1 for x in range(w) if raw[offset + x] < DARK_INK_THRESHOLD)
        row_sums.append(ink)
    return float(sum((row_sums[y + 1] - row_sums[y]) ** 2 for y in range(h - 1))) / max(1, w)


def _col_diff_energy(gray: Image.Image) -> float:
    w, h = gray.size
    if h < 4 or w < 4:
        return 0.0
    raw = gray.tobytes()
    col_sums = [0] * w
    for y in range(h):
        offset = y * w
        for x in range(w):
            if raw[offset + x] < DARK_INK_THRESHOLD:
                col_sums[x] += 1
    return float(sum((col_sums[x + 1] - col_sums[x]) ** 2 for x in range(w - 1))) / max(1, h)


def _detect_quadrant_rotation(image: Image.Image) -> int:
    """Return clockwise degrees (`0`, `90`, `270`) needed to make vertical text lines horizontal."""
    thumb = _thumbnail_gray(image, THUMB_ORIENT_SIDE)
    horiz_energy = _row_diff_energy(thumb)
    vert_energy = _col_diff_energy(thumb)
    if vert_energy <= 1.0 or vert_energy < horiz_energy * 2.2:
        return 0
    # Text lines run vertically: pick 90 CW vs 270 CW by placing denser margin/header at top
    rot_90 = thumb.transpose(Image.Transpose.ROTATE_270)  # 90 deg CW
    rot_270 = thumb.transpose(Image.Transpose.ROTATE_90)  # 270 deg CW
    w90, h90 = rot_90.size
    top_band = max(2, h90 // 4)
    raw_90 = rot_90.tobytes()
    raw_270 = rot_270.tobytes()
    ink_top_90 = sum(1 for b in raw_90[: top_band * w90] if b < DARK_INK_THRESHOLD)
    ink_top_270 = sum(1 for b in raw_270[: top_band * w90] if b < DARK_INK_THRESHOLD)
    return 90 if ink_top_90 >= ink_top_270 else 270


def _detect_skew_angle(image: Image.Image) -> float:
    """Estimate skew angle in `[-7.5, +7.5]` degrees maximizing horizontal line sharpness."""
    thumb = _thumbnail_gray(image, THUMB_DESKEW_SIDE)
    base_energy = _row_diff_energy(thumb)
    if base_energy <= 0.5:
        return 0.0

    best_angle = 0.0
    best_energy = base_energy
    for deg_int in range(-7, 8):
        if deg_int == 0:
            continue
        cand = thumb.rotate(float(deg_int), resample=Image.Resampling.BILINEAR, fillcolor=255)
        energy = _row_diff_energy(cand)
        if energy > best_energy:
            best_energy = energy
            best_angle = float(deg_int)

    for step in (-0.5, -0.25, 0.25, 0.5):
        angle = best_angle + step
        if angle == 0.0:
            continue
        cand = thumb.rotate(angle, resample=Image.Resampling.BILINEAR, fillcolor=255)
        energy = _row_diff_energy(cand)
        if energy > best_energy:
            best_energy = energy
            best_angle = angle

    if abs(best_angle) < 0.75 or best_energy < base_energy * 1.10:
        return 0.0
    return best_angle


def _maybe_stretch_contrast(image: Image.Image) -> tuple[Image.Image, bool]:
    """Stretch dynamic range of washed-out scans without touching clean high-contrast pages."""
    gray = image.convert("L")
    hist = gray.histogram()
    total = sum(hist)
    if total == 0:
        return image, False
    p5_target = total * 0.05
    p95_target = total * 0.95
    acc = 0
    p5 = 0
    p95 = 255
    found_p5 = False
    for val, cnt in enumerate(hist):
        acc += cnt
        if not found_p5 and acc >= p5_target:
            p5 = val
            found_p5 = True
        if acc >= p95_target:
            p95 = val
            break
    span = p95 - p5
    if 12 <= span < 140:
        return ImageOps.autocontrast(image.convert("RGB"), cutoff=1), True
    return image, False


def preprocess_raster(
    image: Image.Image,
    *,
    auto_orient: bool = True,
    deskew: bool = True,
    enhance_contrast: bool = True,
) -> tuple[Image.Image, PreprocessReport]:
    """Normalize a page/photo raster for OCR and report applied operations."""
    out = image.convert("RGB")
    report = PreprocessReport()

    if auto_orient:
        rot_cw = _detect_quadrant_rotation(out)
        if rot_cw == 90:
            out = out.transpose(Image.Transpose.ROTATE_270)
            report.rotated_deg = 90
        elif rot_cw == 270:
            out = out.transpose(Image.Transpose.ROTATE_90)
            report.rotated_deg = 270

    if deskew:
        skew = _detect_skew_angle(out)
        if skew != 0.0:
            out = out.rotate(
                skew,
                resample=Image.Resampling.BICUBIC,
                expand=False,
                fillcolor=(255, 255, 255),
            )
            report.deskewed = True

    if enhance_contrast:
        out, stretched = _maybe_stretch_contrast(out)
        if stretched:
            report.contrast_stretched = True

    return out, report


def preprocess_png_bytes(
    png_data: bytes,
    *,
    auto_orient: bool = True,
    deskew: bool = True,
    enhance_contrast: bool = True,
) -> tuple[bytes, int, int, PreprocessReport]:
    """Preprocess PNG page bytes, returning `(new_png, width, height, report)`."""
    with Image.open(io.BytesIO(png_data)) as img:
        img.load()
        cleaned, report = preprocess_raster(
            img,
            auto_orient=auto_orient,
            deskew=deskew,
            enhance_contrast=enhance_contrast,
        )
    buf = io.BytesIO()
    cleaned.save(buf, format="PNG", optimize=False)
    w, h = cleaned.size
    return buf.getvalue(), w, h, report
