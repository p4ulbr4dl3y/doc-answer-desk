"""Print the index identity of a rendered spec, without calling any model.

The namespace is derived from the DSN, the chunker, the embedder and the corpus version;
a spec that differs in any of them silently reads an empty index. The shell uses this
before the collection so a restored database and a rendered spec are compared, not hoped.

    .venv/bin/python labs/searcher_identity.py --spec ~/.cache/ocrrag/searcher/spec.yaml
"""

from __future__ import annotations

import argparse
import json
import pathlib

import anyio

from ocrrag_core import Pipeline, load_spec
from ocrrag_eval.runner import build_registry


async def identity(spec_path: pathlib.Path) -> dict[str, str]:
    spec = load_spec(spec_path)
    pipeline = await Pipeline.build(spec, build_registry(smoke=False))
    try:
        return {
            "index_hash": pipeline.index_hash,
            "namespace": pipeline.namespace,
            "pipeline_hash": pipeline.pipeline_hash,
        }
    finally:
        await pipeline.aclose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--spec", required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            anyio.run(identity, pathlib.Path(args.spec).expanduser()), ensure_ascii=False
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
