"""Local fuzz target for pdfium wrapper using atheris or libfuzzer.

Part of the sec9 security process (docs/tasks/sec9-security-process.md).
Can be run locally when atheris is installed:
    python tests/security/fuzz_pdfium.py [corpus_dir]
"""

from __future__ import annotations

import sys


def test_one_input(data: bytes) -> None:
    """Fuzz target entry point for atheris/libfuzzer."""
    from ocrrag_core import OcrFailed, UnsupportedFormat
    from ocrrag_lib_pdf.render import render_pages

    try:
        pages = list(render_pages(data))
        # Touch properties of rasters to trigger decoding
        for page in pages:
            _ = page.size
    except (OcrFailed, UnsupportedFormat, ValueError, OSError):
        # Graceful failures on corrupt/malformed PDF bytes
        pass


def main() -> None:
    try:
        import atheris
    except ImportError:
        print("atheris not installed; install atheris to run native pdfium fuzzing")
        sys.exit(0)

    atheris.instrument_all()
    atheris.Setup(sys.argv, test_one_input)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
