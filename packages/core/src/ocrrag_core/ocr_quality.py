"""Admission policy for explicit OCR quality diagnostics, independent of engine imports."""

from __future__ import annotations

from .errors import OcrFailed
from .types import Document


def require_indexable_ocr(document: Document) -> None:
    """Reject explicit failures, including inconsistent page/document diagnostics.

    Missing diagnostics preserve compatibility with engines that do not emit them.
    Unknown or empty explicit statuses fail closed. This is not a correctness check:
    `accepted` means only that the engine's own basic checks passed.
    """
    for key, value in document.attrs.items():
        is_status = key == "hybrid.status" or (
            key.startswith("hybrid.page.") and key.endswith(".status")
        )
        if is_status and value != "accepted":
            # Do not expose OCR text, model error messages or arbitrary attr values.
            raise OcrFailed(
                "OCR quality requires review; document was not indexed. "
                "Provide a better scan or rerun OCR after resolving the quality issue."
            )
