"""Read a recorded OCR corpus: one JSONL per document, one line per page.

The corpus produced by the reference run (see `docs/adr/0005-model-baseline.md`) is the
only ground material we have for real layouts, so both tuning and CI read it through
this module and never through the model.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from ocrrag_core import ConfigError

FIELDS = ("doc", "page", "px", "raw")


@dataclass(frozen=True)
class CorpusDoc:
    """One document of the corpus: its bytes are the JSONL it was recorded into."""

    doc_id: str
    uri: str
    data: bytes
    pages: int
    category: str = ""
    content_hash: str = ""

    @property
    def page_count(self) -> int:
        return self.pages


def load_corpus(root: str | Path, *, limit: int | None = None) -> list[CorpusDoc]:
    """Every `*.jsonl` under `root`, sorted by name; `limit` takes the first N documents."""
    path = Path(root)
    if not path.is_dir():
        raise ConfigError(f"corpus directory does not exist: {path}")
    if limit is not None and limit < 1:
        raise ConfigError(f"limit must be >= 1, got {limit}")

    docs: list[CorpusDoc] = []
    for file in sorted(path.glob("*.jsonl")):
        if limit is not None and len(docs) >= limit:
            break
        data = file.read_bytes()
        header = _first_row(data, file)
        docs.append(
            CorpusDoc(
                doc_id=file.stem,
                uri=file.name,
                data=data,
                pages=_as_int(header.get("pages")),
                category=_as_str(header.get("category")),
                content_hash=_as_str(header.get("doc_sha256")) or hashlib.sha256(data).hexdigest(),
            )
        )
    if not docs:
        raise ConfigError(f"no *.jsonl documents under {path}")
    return docs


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
