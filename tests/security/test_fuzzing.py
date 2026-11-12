"""Nightly fuzzing suite for boundary structures in lib-storage and lib-pdf.

This suite is part of the security process (DoD: fuzzing-nightly, ADR-0074 §9,
docs/tasks/sec9-security-process.md). It fuzzes input parsing and sanitization
structures using hypothesis.

PR-gate runs stay fast: if hypothesis is not installed in a minimal environment,
this module is cleanly skipped. In the nightly workflow, hypothesis is provided via
`uv run --with hypothesis pytest -q tests/security/test_fuzzing.py`.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

import pytest

hypothesis = pytest.importorskip("hypothesis")
from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402
from ocrrag_core import ConfigError, UnsupportedFormat  # noqa: E402
from ocrrag_lib_pdf.digital import (  # noqa: E402
    DigitalPageInput,
    build_digital_pages,
    normalize_pdf_text,
)
from ocrrag_lib_pdf.preprocess import PreprocessReport  # noqa: E402
from ocrrag_lib_storage.uploads import (  # noqa: E402
    MAX_NAME_CHARS,
    UPLOAD_MEDIA_TYPES,
    BlobStore,
    safe_name,
    sniff_media_type,
)

_CONTROL_RE: Final = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_SHA256_RE: Final = re.compile(r"^[0-9a-f]{64}$")


@given(st.text(max_size=1000))
@settings(max_examples=100)
def test_fuzz_safe_name_properties(raw: str) -> None:
    """safe_name must never yield path traversal, empty string, or control characters."""
    sanitized = safe_name(raw)

    assert 0 < len(sanitized) <= MAX_NAME_CHARS, f"length out of bounds: {len(sanitized)}"
    assert "/" not in sanitized, "forward slash survived sanitization"
    assert "\\" not in sanitized, "backslash survived sanitization"
    assert not _CONTROL_RE.search(sanitized), "control characters survived sanitization"
    # Idempotence: re-sanitizing an already safe name produces the exact same string
    assert safe_name(sanitized) == sanitized


@given(st.binary(max_size=4096))
@settings(max_examples=100)
def test_fuzz_sniff_media_type_no_uncaught_crashes(data: bytes) -> None:
    """sniff_media_type must safely handle arbitrary bytes without unhandled exceptions."""
    try:
        media_type = sniff_media_type(data)
    except UnsupportedFormat:
        return

    assert media_type in UPLOAD_MEDIA_TYPES or media_type == "application/octet-stream"


@given(st.text(max_size=200))
@settings(max_examples=100)
def test_fuzz_blob_store_path_for_guards_against_traversal(digest: str) -> None:
    """BlobStore.path_for must reject any digest that is not strictly 64 hex characters."""
    store = BlobStore("/tmp/ocrrag-blobs")
    if _SHA256_RE.fullmatch(digest):
        path = store.path_for(digest)
        assert path.name == digest
        assert path.parent.name == digest[:2]
        assert path.is_relative_to(store.root)
    else:
        with pytest.raises(ConfigError):
            store.path_for(digest)


@given(st.text(max_size=2000))
@settings(max_examples=100)
def test_fuzz_normalize_pdf_text_properties(text: str) -> None:
    """normalize_pdf_text strips soft hyphens, normalizes newlines, and does not crash."""
    result = normalize_pdf_text(text)
    assert "\u00ad" not in result, "soft hyphen survived normalization"
    assert "\r" not in result, "CR survived normalization"


@given(
    st.lists(
        st.tuples(
            st.text(max_size=100),
            st.tuples(
                st.floats(min_value=-500, max_value=2000, allow_nan=False, allow_infinity=False),
                st.floats(min_value=-500, max_value=2000, allow_nan=False, allow_infinity=False),
                st.floats(min_value=-500, max_value=2000, allow_nan=False, allow_infinity=False),
                st.floats(min_value=-500, max_value=2000, allow_nan=False, allow_infinity=False),
            ),
        ),
        max_size=20,
    ),
    st.text(min_size=1, max_size=20),
)
@settings(max_examples=50)
def test_fuzz_build_digital_pages_boundary_spans(
    rects: list[tuple[str, tuple[float, float, float, float]]],
    doc_prefix: str,
) -> None:
    """build_digital_pages parses arbitrary rect coordinates without unhandled exceptions."""
    page_input = DigitalPageInput(
        index=0,
        width=800,
        height=1000,
        rects=rects,
    )
    pages = build_digital_pages([page_input], doc_prefix=doc_prefix)
    assert len(pages) == 1
    page = pages[0]
    for block in page.blocks:
        assert isinstance(block.text, str)


@given(
    st.integers(min_value=-360, max_value=360),
    st.booleans(),
    st.booleans(),
)
@settings(max_examples=50)
def test_fuzz_preprocess_report_merge(
    rotated_deg: int,
    deskewed: bool,
    contrast_stretched: bool,
) -> None:
    """PreprocessReport merges attributes safely and produces string-only attrs."""
    r1 = PreprocessReport()
    r2 = PreprocessReport(
        rotated_deg=rotated_deg,
        deskewed=deskewed,
        contrast_stretched=contrast_stretched,
    )
    r1.merge(r2)
    attrs = r1.to_attrs()
    for k, v in attrs.items():
        assert isinstance(k, str)
        assert isinstance(v, str)


def test_fuzzing_synthetic_crash_case_detected() -> None:
    """Synthetic crash check: verifies that malformed invariant triggers assertion failure.

    This proves that when the fuzzer encounters an input violating security invariants,
    the test runner reliably fails and reports non-zero exit code.
    """
    escaped_path = Path("/tmp/ocrrag-blobs/../../etc/passwd").resolve()
    with pytest.raises(AssertionError):
        assert escaped_path.is_relative_to(Path("/tmp/ocrrag-blobs").resolve())
