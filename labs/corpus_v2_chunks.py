"""Turn completed corpus-v2 OCR page recordings into stable chunks.

One document -> one `chunks-v2/<doc_id>.jsonl`. The chunk ids must be the ids ingest will
produce later, so the document id is the PDF content hash (`sha256[:16]`) and the chunker is
the same `layout` plugin with the same options as `labs/sft_spec.tmpl.yaml`.

Only complete documents are chunked: every page 1..N present, the recording's PDF hash equal
to the manifest, and no page stopped early. A partial recording would put a chunk boundary at
the last uploaded page and shift every chunk after it.

    uv run python labs/corpus_v2_chunks.py --pages-dir /tmp/v2pages \
        --out data/corpus-v2/chunks --run-id uocr2-q4km-ru-v2-20261106 \
        --doc finance__cbr-ru__ofs-4q2025-1q2026-d2c6709e
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import sys
from typing import Any

import anyio
from ocrrag_core import Block, ChunkOptions, Document, Page
from ocrrag_core.types import BBox
from ocrrag_lib_uocr_format import ParseError, attach_tables, parse_pages
from ocrrag_plugin_chunker_layout import LayoutChunker
from ocrrag_plugin_chunker_layout.chunker import LayoutSettings

FRAME = 1000
DEFAULT_MANIFEST = pathlib.Path("data/corpus-v2/manifest.jsonl")
DEFAULT_OUT = pathlib.Path("data/corpus-v2/chunks")
HF_REPO = "p4ulbr4dl3y/ocrrag-plain-corpus-v2"


def rows_of(path: pathlib.Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def manifest_of(path: pathlib.Path) -> dict[str, dict[str, Any]]:
    return {row["doc_id"]: row for row in rows_of(path)}


def unique_pages(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Two OCR workers on one doc append the same page twice; last writer wins."""
    by_page = {int(row["page"]): row for row in rows}
    return [by_page[number] for number in sorted(by_page)]


def complete(manifest: dict[str, Any], rows: list[dict[str, Any]]) -> tuple[bool, str]:
    """A document is ready only when its OCR run is complete, not when the file exists."""
    expected = int(manifest["pages"])
    pages = sorted(int(row["page"]) for row in unique_pages(rows))
    if pages != list(range(1, expected + 1)):
        return False, f"pages {len(pages)}/{expected}, set mismatch"
    if any(str(row.get("doc_sha256") or "") != manifest["sha256"] for row in rows):
        return False, "pdf sha256 differs from manifest"
    stopped = [int(row["page"]) for row in rows if row.get("finish_reason") != "stop"]
    if stopped:
        return False, f"finish_reason != stop on pages {stopped[:5]}"
    return True, ""


def _bbox(raw: tuple[int, int, int, int] | None, width: int, height: int) -> BBox | None:
    if raw is None or width <= 0 or height <= 0:
        return None
    x0, x1 = sorted((raw[0], raw[2]))
    y0, y1 = sorted((raw[1], raw[3]))

    def scale(value: int, side: int) -> float:
        return round(min(max(value * side / FRAME, 0.0), float(side)), 2)

    return BBox(
        x0=scale(x0, width),
        y0=scale(y0, height),
        x1=scale(x1, width),
        y1=scale(y1, height),
    )


def document(
    manifest: dict[str, Any], rows: list[dict[str, Any]]
) -> tuple[Document, dict[str, int]]:
    digest = manifest["sha256"]
    pages: list[Page] = []
    counters = {"parsed": 0, "skipped": 0, "recovered": 0, "dropped": 0, "unknown": 0}
    for row in unique_pages(rows):
        try:
            parsed_pages = parse_pages(
                str(row["raw"]),
                first_index=int(row["page"]) - 1,
                allow_missing_marker=True,
                tolerant=True,
            )
        except ParseError:
            counters["skipped"] += 1
            continue
        width, height = (int(value) for value in (row.get("px") or (0, 0)))
        for parsed in parsed_pages:
            counters["parsed"] += 1
            counters["recovered"] += parsed.recovered
            counters["dropped"] += parsed.dropped
            counters["unknown"] += parsed.unknown_labels
            blocks = []
            for position, item in enumerate(parsed.blocks):
                bbox = _bbox(item.bbox, width=width, height=height)
                if not item.text and bbox is None:
                    continue
                blocks.append(
                    Block(
                        id=f"{digest[:8]}-p{parsed.index}-b{position}",
                        type=item.type,
                        text=item.text,
                        bbox=bbox,
                    )
                )
            pages.append(
                Page(
                    index=parsed.index,
                    width=width,
                    height=height,
                    blocks=tuple(blocks),
                )
            )
    pages.sort(key=lambda page: page.index)
    return (
        attach_tables(
            Document(
                id=digest[:16],
                source=manifest["file"],
                content_hash=digest,
                source_name=pathlib.Path(manifest["file"]).name,
                media_type="application/pdf",
                pages=tuple(pages),
                attrs={"ocr": "unlimited", "corpus_version": "v2"},
            )
        ),
        counters,
    )


def write_doc(
    out_dir: pathlib.Path,
    manifest: dict[str, Any],
    rows: list[dict[str, Any]],
    run_id: str,
    chunk_opts: ChunkOptions,
) -> dict[str, Any]:
    doc, counters = document(manifest, rows)

    async def chunk() -> list[Any]:
        plugin = LayoutChunker()
        await plugin.setup(LayoutSettings(), None)
        return await plugin.chunk(doc, chunk_opts)

    chunks = anyio.run(chunk)
    path = out_dir / f"{manifest['doc_id']}.jsonl"
    tmp = path.with_suffix(".jsonl.tmp")
    with tmp.open("w", encoding="utf-8") as sink:
        for item in chunks:
            record = {
                "chunk_id": item.id,
                "document_id": item.document_id,
                "doc_id": manifest["doc_id"],
                "corpus_version": "v2",
                "ocr_run": run_id,
                "category": manifest["category"],
                "source": manifest["source"],
                "source_url": manifest["source_url"],
                "title": manifest["title"],
                "license": manifest["license"],
                "order": item.order,
                "page_from": item.page_from,
                "page_to": item.page_to,
                "kind": "table" if "<table>" in item.text else "plain",
                "chars": len(item.text),
                "text_sha256": hashlib.sha256(item.text.encode()).hexdigest(),
                "block_ids": list(item.block_ids),
                "attrs": item.attrs,
                "text": item.text,
            }
            sink.write(json.dumps(record, ensure_ascii=False) + "\n")
    tmp.replace(path)
    return {
        "doc_id": manifest["doc_id"],
        "document_id": doc.id,
        "pages": len(doc.pages),
        "chunks": len(chunks),
        "table_chunks": sum("<table>" in item.text for item in chunks),
        "chars": sum(len(item.text) for item in chunks),
        "path": str(path),
        **counters,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="corpus_v2_chunks", description=__doc__.splitlines()[0])
    parser.add_argument("--manifest", type=pathlib.Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--pages-dir", type=pathlib.Path, default=pathlib.Path("/tmp/v2pages"))
    parser.add_argument("--out", type=pathlib.Path, default=DEFAULT_OUT)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--doc", action="append", default=[])
    parser.add_argument("--all-ready", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--max-tokens", type=int, default=800)
    parser.add_argument("--overlap", type=int, default=120)
    parser.add_argument("--min-tokens", type=int, default=24)
    args = parser.parse_args(argv)

    manifests = manifest_of(args.manifest)
    selected = args.doc or (sorted(manifests) if args.all_ready else [])
    if not selected:
        parser.error("name at least one --doc or pass --all-ready")
    unknown = sorted(set(selected) - set(manifests))
    if unknown:
        parser.error(f"not in manifest: {unknown}")

    args.out.mkdir(parents=True, exist_ok=True)
    summary_path = args.out / "manifest.jsonl"
    summary = {row["doc_id"]: row for row in rows_of(summary_path)} if summary_path.exists() else {}
    opts = ChunkOptions(
        max_tokens=args.max_tokens,
        overlap=args.overlap,
        min_tokens=args.min_tokens,
    )
    done = 0
    for doc_id in selected:
        if doc_id in summary and not args.force:
            print(f"skip {doc_id}: chunks already built")
            continue
        manifest = manifests[doc_id]
        path = args.pages_dir / f"{doc_id}.jsonl"
        if not path.exists():
            print(f"skip {doc_id}: no pages at {path}", file=sys.stderr)
            continue
        rows = rows_of(path)
        ready, why = complete(manifest, rows)
        if not ready:
            print(f"skip {doc_id}: {why}", file=sys.stderr)
            continue
        result = write_doc(args.out, manifest, rows, args.run_id, opts)
        summary[doc_id] = result
        done += 1
        print(
            f"{doc_id}: {result['pages']} pages -> {result['chunks']} chunks "
            f"({result['table_chunks']} table, {result['chars']} chars)"
        )
        summary_path.write_text(
            "".join(json.dumps(summary[key], ensure_ascii=False) + "\n" for key in sorted(summary)),
            encoding="utf-8",
        )
    print(f"wrote {done} document(s) to {args.out}")
    return 0 if done or all(doc_id in summary for doc_id in selected) else 1


if __name__ == "__main__":
    raise SystemExit(main())
