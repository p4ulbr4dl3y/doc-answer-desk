"""Index a completed corpus-v2 document through the real ingest pipeline.

The page recordings are fed to `ReplayOcr`, so the chunker, the embedder and the store are
the same objects production uses. The namespace is derived from the spec, not configured:
set `OCRRAG_CORPUS_VERSION` (and `OCRRAG_CORPUS`) before running, and this script prints
the namespace it wrote.

The prebuilt `chunks-v2/<doc_id>.jsonl` is the oracle for chunk ids: the questions were
asked against those ids, so an ingest that produces different ids is a bug, not a rename.
The script checks every document and stops before writing when they disagree.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

import anyio

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import sft_rig  # noqa: E402
from corpus_v2_chunks import complete, manifest_of, rows_of, unique_pages  # noqa: E402
from ocrrag_core import RawDoc, load_spec  # noqa: E402
from ocrrag_core.pipeline import Pipeline  # noqa: E402
from ocrrag_eval.replay import REPLAY_MEDIA_TYPE  # noqa: E402

DEFAULT_MANIFEST = pathlib.Path("data/corpus-v2/manifest.jsonl")
DEFAULT_PAGES = pathlib.Path("/tmp/v2pages")
DEFAULT_CHUNKS = pathlib.Path("data/corpus-v2/chunks")


def recording(rows: list[dict[str, object]]) -> bytes:
    """One page per line, deduplicated by page number: replay itself does not dedupe."""
    unique = unique_pages(rows)  # type: ignore[arg-type]
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in unique).encode()


def expected_ids(path: pathlib.Path) -> list[str]:
    return [json.loads(line)["chunk_id"] for line in path.read_text().splitlines() if line.strip()]


async def ingest_one(
    pipeline: Pipeline,
    manifest: dict[str, object],
    pages: pathlib.Path,
    chunks: pathlib.Path,
    *,
    force: bool,
) -> dict[str, object]:
    doc_id = str(manifest["doc_id"])
    path = pages / f"{doc_id}.jsonl"
    if not path.exists():
        raise SystemExit(f"no pages for {doc_id}: {path}")
    rows = rows_of(path)
    ready, why = complete(manifest, rows)
    if not ready:
        raise SystemExit(f"{doc_id}: {why}")

    digest = str(manifest["sha256"])
    raw = RawDoc(
        uri=str(manifest["file"]),
        data=recording(rows),
        media_type=REPLAY_MEDIA_TYPE,
        content_hash=digest,
    )
    document_id = digest[:16]
    store = pipeline._need("store")
    if not force and await store.document(pipeline.namespace, document_id) is not None:
        return {"doc_id": doc_id, "document_id": document_id, "skipped": True}

    result = await pipeline.ingest_document(
        raw,
        title=str(manifest.get("title") or ""),
        source_name=pathlib.Path(str(manifest["file"])).name,
        attrs={
            "corpus_version": "v2",
            "doc_id": doc_id,
            "category": str(manifest.get("category") or ""),
            "source": str(manifest.get("source") or ""),
            "license": str(manifest.get("license") or ""),
            "source_url": str(manifest.get("source_url") or ""),
        },
    )
    got = [chunk.id for chunk in result.chunks]
    want = expected_ids(chunks / f"{doc_id}.jsonl")
    if got != want:
        raise SystemExit(
            f"{doc_id}: ingest produced {len(got)} chunks, prebuilt file has {len(want)}; "
            f"first difference at {next((i for i, (a, b) in enumerate(zip(got, want)) if a != b), 'end')}"
        )
    return {
        "doc_id": doc_id,
        "document_id": document_id,
        "pages": len(result.document.pages),
        "chunks": len(got),
        "table_chunks": sum("<table>" in chunk.text for chunk in result.chunks),
    }


async def run(args: argparse.Namespace) -> int:
    manifests = manifest_of(args.manifest)
    if args.doc:
        selected = args.doc
    else:
        # The manifest also lists batch B, whose OCR has not run yet: no pages, no chunks.
        selected = sorted(
            doc_id
            for doc_id in manifests
            if (args.pages_dir / f"{doc_id}.jsonl").exists()
            and (args.chunks / f"{doc_id}.jsonl").exists()
        )
        missing = sorted(set(manifests) - set(selected))
        if missing:
            print(f"not run yet: {len(missing)} document(s) without pages/chunks")
    unknown = sorted(set(selected) - set(manifests))
    if unknown:
        raise SystemExit(f"not in manifest: {unknown}")

    rendered = sft_rig.render_spec()
    spec = load_spec(rendered)
    async with await Pipeline.build(spec, sft_rig.registry()) as pipeline:
        print(f"namespace: {pipeline.namespace}")
        print(f"table: {sft_rig.TABLE}, documents: {len(selected)}")
        written: list[dict[str, object]] = []
        for index, doc_id in enumerate(selected, 1):
            made = await ingest_one(
                pipeline,
                manifests[doc_id],
                args.pages_dir,
                args.chunks,
                force=args.force,
            )
            written.append(made)
            if made.get("skipped"):
                print(f"[{index}/{len(selected)}] {doc_id}: already indexed")
            else:
                print(
                    f"[{index}/{len(selected)}] {doc_id}: {made['pages']} pages, "
                    f"{made['chunks']} chunks ({made['table_chunks']} table)"
                )
        count = await pipeline._need("store").count(pipeline.namespace)
        docs = len(await pipeline.document_stats())
        summary = {
            "namespace": pipeline.namespace,
            "table": sft_rig.TABLE,
            "documents": docs,
            "chunks": count,
            "requested": len(selected),
            "skipped": sum(1 for row in written if row.get("skipped")),
        }
        print(json.dumps(summary, ensure_ascii=False))
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps({"summary": summary, "documents": written}, indent=1))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="corpus_v2_ingest", description=__doc__.splitlines()[0])
    parser.add_argument("--manifest", type=pathlib.Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--pages-dir", type=pathlib.Path, default=DEFAULT_PAGES)
    parser.add_argument("--chunks", type=pathlib.Path, default=DEFAULT_CHUNKS)
    parser.add_argument("--doc", action="append", default=[])
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--out", type=pathlib.Path, default=None)
    return anyio.run(run, parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
