"""Turn the served corpus into a file a Colab box can search without postgres.

The environment that GRPO rewards against has to be the environment that serves, and the served
environment is a postgres table with pgvector on a box behind NAT. Two things come out of that:
the trainer in Colab needs a tunnel to reach it (20 s per search, and the box went down twice
tonight), and the reward is only as reproducible as that box's uptime.

The corpus is small enough that the store is not the hard part: 13 244 chunks of 1024 float32
are 54 MB, and an exact cosine over them is milliseconds on a GPU. What the export must preserve
is not the mechanism but the inputs - the same chunk ids, the same text, the same vectors - so a
search can be replayed and compared against the pgvector one. That comparison is the gate; this
file alone is not proof of parity.

    ssh firebat 'docker exec ocrrag-pgvector psql -U ocrrag -d ocrrag -c "\\copy (...) to stdout
        with (format csv, header true)"' | gzip > corpus.csv.gz
    python labs/deep_corpus_export.py --csv corpus.csv.gz --out ~/.cache/ocrrag/corpus/corpus.npz
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import pathlib

import numpy as np

COLUMNS = [
    "ns",
    "chunk_id",
    "document_id",
    "text",
    "page_from",
    "page_to",
    "order_idx",
    "embedding",
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--csv", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    path = pathlib.Path(args.csv).expanduser()
    out = pathlib.Path(args.out).expanduser()
    digest = hashlib.sha256(path.read_bytes()).hexdigest()[:16]

    meta: list[tuple[str, str, str, int, int, int]] = []
    texts: list[str] = []
    vectors: list[np.ndarray] = []

    # The chunk text holds newlines and commas, and psql csv-quotes them: read with the csv
    # module over the stream, not line by line. The vector is the last column and is `[..]`.
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        if header != COLUMNS:
            raise SystemExit(f"unexpected columns: {header}")
        for fields in reader:
            if not fields:
                continue
            ns, chunk_id, document_id, text, page_from, page_to, order_idx, vector_text = fields
            vector = np.asarray(
                [float(value) for value in vector_text.strip().strip("[]").split(",")],
                dtype=np.float32,
            )
            if vectors and vector.shape != vectors[0].shape:
                raise SystemExit(f"vector width changed at {chunk_id}: {vector.shape}")
            meta.append((ns, chunk_id, document_id, int(page_from), int(page_to), int(order_idx)))
            texts.append(text)
            vectors.append(vector)

    matrix = np.stack(vectors)
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True) + 1e-12
    out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        out,
        matrix=matrix,
        texts=np.asarray(texts, dtype=object),
        meta=np.asarray(meta, dtype=object),
        source_sha256=np.asarray(digest),
    )
    print(
        json.dumps(
            {
                "chunks": int(matrix.shape[0]),
                "dim": int(matrix.shape[1]),
                "documents": len({row[2] for row in meta}),
                "namespaces": sorted({row[0] for row in meta}),
                "csv_sha256_16": digest,
                "out": str(out),
                "bytes": out.stat().st_size,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
