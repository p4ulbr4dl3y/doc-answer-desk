"""The reader accepts two shapes: a recording, and the file the recording was made from."""

from __future__ import annotations

import hashlib
import json

import pytest
from ocrrag_core import ConfigError
from ocrrag_eval.corpus import PDF_MEDIA_TYPE, RECORDING_PATTERN, load_corpus
from ocrrag_eval.replay import REPLAY_MEDIA_TYPE

PAGE = {
    "doc": "a",
    "page": 1,
    "pages": 2,
    "px": [100, 200],
    "raw": "<|det|>text [0, 0, 10, 10]<|/det|>hi",
}


def _recording(root, name: str = "a.jsonl") -> None:
    rows = [dict(PAGE, page=page) for page in (1, 2)]
    (root / name).write_text("\n".join(json.dumps(row) for row in rows) + "\n")


def test_a_recording_is_its_own_document(tmp_path):
    _recording(tmp_path)

    (doc,) = load_corpus(tmp_path)

    assert doc.media_type == REPLAY_MEDIA_TYPE
    assert doc.pages == 2
    assert doc.content_hash == hashlib.sha256((tmp_path / "a.jsonl").read_bytes()).hexdigest()


def test_the_file_behind_a_recording_is_read_as_bytes(tmp_path):
    # Real bytes are opaque here: no page count until an OCR engine reads them.
    (tmp_path / "a.pdf").write_bytes(b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n")

    (doc,) = load_corpus(tmp_path, pattern="*.pdf")

    assert doc.media_type == PDF_MEDIA_TYPE
    assert doc.pages == 0
    assert doc.doc_id == "a"


def test_the_default_pattern_is_the_recording(tmp_path):
    _recording(tmp_path)
    (tmp_path / "a.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")

    assert [doc.uri for doc in load_corpus(tmp_path)] == ["a.jsonl"]
    assert RECORDING_PATTERN == "*.jsonl"


def test_a_pattern_that_matches_nothing_names_itself(tmp_path):
    _recording(tmp_path)

    with pytest.raises(ConfigError, match=r"no \*\.pdf documents"):
        load_corpus(tmp_path, pattern="*.pdf")
