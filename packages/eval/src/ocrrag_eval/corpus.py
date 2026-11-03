"""Read a corpus: either recorded JSONL pages, or the files those pages were read from.

Two shapes, one reader. `*.jsonl` is a recording: the bytes are the page stream and the
replay OCR engine needs nothing else. A real document (say `*.pdf`) is the other way round:
the bytes are what a user would upload and the replay engine finds the page stream beside
the corpus through its own `markup_dir`, so a golden quote resolves against a `document_id`
that is the hash of the real file.
"""

from __future__ import annotations

import hashlib
import mimetypes
from dataclasses import dataclass
from pathlib import Path

from ocrrag_core import ConfigError

from .replay import REPLAY_MEDIA_TYPE

FIELDS = ("doc", "page", "px", "raw")

# Only a recording is parseable here: any other container is opaque bytes to this module.
RECORDING_PATTERN = "*.jsonl"
PDF_MEDIA_TYPE = "application/pdf"


@dataclass(frozen=True)
class CorpusDoc:
    """One document of the corpus: its bytes are the JSONL it was recorded into."""

    doc_id: str
    uri: str
    data: bytes
    pages: int
    category: str = ""
    content_hash: str = ""
    media_type: str = REPLAY_MEDIA_TYPE

    @property
    def page_count(self) -> int:
        return self.pages


def load_corpus(
    root: str | Path, *, limit: int | None = None, pattern: str = RECORDING_PATTERN
) -> list[CorpusDoc]:
    """Every `pattern` file under `root`, sorted by name; `limit` takes the first N.

    A recording carries its own page count and category in the first line; any other file
    is opaque, so its page count stays 0 until an OCR engine says otherwise.
    """
    path = Path(root)
    if not path.is_dir():
        raise ConfigError(f"corpus directory does not exist: {path}")
    if limit is not None and limit < 1:
        raise ConfigError(f"limit must be >= 1, got {limit}")

    recording = pattern == RECORDING_PATTERN
    docs: list[CorpusDoc] = []
    for file in sorted(path.glob(pattern)):
        if limit is not None and len(docs) >= limit:
            break
        data = file.read_bytes()
        header = _first_row(data, file) if recording else {}
        docs.append(
            CorpusDoc(
                doc_id=file.stem,
                uri=file.name,
                data=data,
                pages=_as_int(header.get("pages")),
                category=_as_str(header.get("category")),
                content_hash=hashlib.sha256(data).hexdigest(),
                media_type=REPLAY_MEDIA_TYPE if recording else _media_type(file),
            )
        )
    if not docs:
        raise ConfigError(f"no {pattern} documents under {path}")
    return docs


def _media_type(file: Path) -> str:
    guessed, _ = mimetypes.guess_type(file.name)
    return guessed or "application/octet-stream"


def _as_int(value: object) -> int:
    return value if isinstance(value, int) else 0


def _as_str(value: object) -> str:
    return value if isinstance(value, str) else ""


def _first_row(data: bytes, file: Path) -> dict[str, object]:
    import json

    for line in data.decode("utf-8").splitlines():
        if line.strip():
            row: dict[str, object] = json.loads(line)
            missing = [field for field in FIELDS if field not in row]
            if missing:
                raise ConfigError(f"{file.name}: page record has no {', '.join(missing)}")
            return row
    raise ConfigError(f"{file.name}: document has no pages")
