"""Path adapter: suffixes, deterministic expansion, byte-exact hashing."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from ocrrag_core import ConfigError, DocumentStat, PermanentError, UnsupportedFormat
from ocrrag_services import AttrFacet, OriginFacet, expand_paths, media_type_for, read_raw
from ocrrag_services.use_cases.documents import (
    corpus_facets,
    matches_corpus_filters,
    origin_bucket,
    parse_attr_pair,
)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("scan.PDF", "application/pdf"),
        ("photo.png", "image/png"),
        ("photo.jpeg", "image/jpeg"),
        ("notes.md", "text/markdown"),
        ("notes.txt", "text/plain"),
        ("table.csv", "text/csv"),
        (
            "doc.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
        ("sheet.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    ],
)
def test_media_type_for_known_suffixes(name: str, expected: str) -> None:
    assert media_type_for(Path(name)) == expected


def test_media_type_for_unknown_suffix_is_typed() -> None:
    with pytest.raises(UnsupportedFormat, match="unsupported file type"):
        media_type_for(Path("archive.zip"))


def test_expand_paths_deduplicates_and_skips_hidden(tmp_path: Path) -> None:
    first = tmp_path / "a.txt"
    first.write_text("alpha", encoding="utf-8")
    nested = tmp_path / "sub"
    nested.mkdir()
    second = nested / "b.md"
    second.write_text("beta", encoding="utf-8")
    hidden = tmp_path / ".secret"
    hidden.mkdir()
    (hidden / "c.txt").write_text("gamma", encoding="utf-8")
    (tmp_path / "skip.zip").write_text("", encoding="utf-8")

    found = expand_paths([tmp_path, first])

    assert {path.name for path in found} == {"a.txt", "b.md"}


def test_expand_paths_rejects_an_empty_directory(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="no supported files"):
        expand_paths([tmp_path])


def test_expand_paths_rejects_an_explicit_unknown_file(tmp_path: Path) -> None:
    archive = tmp_path / "archive.zip"
    archive.write_text("", encoding="utf-8")
    with pytest.raises(UnsupportedFormat):
        expand_paths([archive])


def test_expand_paths_rejects_a_missing_path(tmp_path: Path) -> None:
    with pytest.raises(PermanentError, match="no such file"):
        expand_paths([tmp_path / "missing.txt"])


async def test_read_raw_hashes_the_same_bytes(tmp_path: Path) -> None:
    path = tmp_path / "note.txt"
    path.write_bytes(b"hello")

    raw = await read_raw(path)

    assert raw.data == b"hello"
    assert raw.media_type == "text/plain"
    assert raw.content_hash == hashlib.sha256(b"hello").hexdigest()
    assert raw.uri == str(path)


def test_attr_pairs_are_parsed_once_and_provenance_is_refused() -> None:
    """A filter names a reader tag: a value may carry `=`, a provenance key is a 400."""
    assert parse_attr_pair("collection=2026") == ("collection", "2026")
    assert parse_attr_pair("  note = a=b  ") == ("note", "a=b")
    with pytest.raises(ConfigError, match="key=value"):
        parse_attr_pair("collection")
    for raw in ("=2026", "collection="):
        with pytest.raises(ConfigError, match="must not be blank"):
            parse_attr_pair(raw)
    with pytest.raises(ConfigError, match="provenance"):
        parse_attr_pair("dpi=300")
    with pytest.raises(ConfigError, match="at most 64"):
        parse_attr_pair(f"{'k' * 65}=v")


def test_facets_count_reader_tags_only_and_bucket_the_unrecorded_origin() -> None:
    """Counts come from the whole set; provenance keys describe the pipeline, not the tag bar."""
    stats = [
        DocumentStat(
            document_id="a",
            chunks=1,
            page_from=0,
            page_to=0,
            origin="upload",
            attrs={"collection": "2026", "dpi": "300"},
        ),
        DocumentStat(document_id="b", chunks=1, page_from=0, page_to=0, attrs={"ocr": "fake"}),
        DocumentStat(
            document_id="c",
            chunks=1,
            page_from=0,
            page_to=0,
            origin="",
            attrs={"collection": "2026"},
        ),
        DocumentStat(document_id="d", chunks=1, page_from=0, page_to=0, origin="path", attrs={}),
    ]

    facets = corpus_facets(stats)

    assert facets.origins == (
        OriginFacet(origin="upload", count=1),
        OriginFacet(origin="path", count=1),
        OriginFacet(origin="unknown", count=2),
    )
    assert facets.attrs == (AttrFacet(key="collection", value="2026", count=2),)
    assert origin_bucket("connector") == "connector"
    assert origin_bucket("cloud") == "unknown", "a future origin must not vanish from the bar"
    assert matches_corpus_filters(stats[0], ("upload",), (("collection", "2026"),)) is True
    assert matches_corpus_filters(stats[0], ("upload",), (("collection", "2025"),)) is False
    assert matches_corpus_filters(stats[0], ("upload", "path"), ()) is True
    assert matches_corpus_filters(stats[0], ("path",), ()) is False
    assert matches_corpus_filters(stats[1], ("unknown",), ()) is True
