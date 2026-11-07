"""Pipeline identity: runtime fingerprint, index fingerprint and the namespace derived from it.

Identity is its own reason to change. A stage or option that should or should not reindex
the corpus is decided here, and a caller sees the result as `Pipeline.pipeline_hash`,
`Pipeline.index_hash` and `Pipeline.namespace`.
"""

# These modules are one implementation of `Pipeline`: private members are package-internal.
# pyright: reportPrivateUsage=false, reportUnusedFunction=false

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from .ports import Embedder, Plugin
from .spec import PipelineSpec, StageRef
from .stage_kinds import INDEX_PORTS, STAGE_KINDS

# Options that change the stored bytes. Retrieval, reranking, answer and budgets are
# per-request knobs: turning a reranker on must not demand a reindex.
INDEX_OPTION_FIELDS: tuple[str, ...] = ("ocr", "chunk", "embed")


def hash_spec(spec: PipelineSpec) -> str:
    """Full runtime fingerprint: every stage, every option, minus per-turn dialogue."""
    payload: dict[str, Any] = spec.model_dump(mode="json")
    # Per-request dialogue is not part of pipeline identity: hashing it would change the
    # namespace on every chat turn and force a full reindex. Drop the key instead of
    # emptying it, so hashes computed before `history` existed stay valid.
    payload["options"]["answer"].pop("history", None)
    # `AnswerOptions.progress` is excluded at the field level: a callback has no JSON form.
    # A trace sink is diagnostics, not pipeline identity: a run with `trace_path` set must
    # share the namespace of an untraced one, or turning tracing on would re-index the
    # corpus and make the two runs incomparable.
    for stage in payload.get("stages", ()):
        stage.get("config", {}).pop("trace_path", None)
        # The same for the provenance a trace carries: it names the shard that
        # collected the turn, not the pipeline that produced it. Two shards of one
        # collection must share the namespace of a single run.
        stage.get("config", {}).pop("trace_meta", None)
    return _digest(payload)


def index_hash(spec: PipelineSpec) -> str:
    """Index fingerprint: the corpus, the stages that shape it, and their options.

    A namespace is derived from this, so two pipelines that store the same bytes share
    an index, and two that do not, never do. Answerer, retriever, reranker and their
    options are deliberately absent.
    """
    options = spec.options.model_dump(mode="json")
    payload: dict[str, Any] = {
        "corpus": spec.corpus,
        "corpus_version": spec.corpus_version,
        # Only the fields that decide the stored bytes. `id`, `escalate_to` and the rest of
        # `StageRef` describe how a stage participates in a query, so hashing them would
        # send every user of an existing index to reindex over a spelling change.
        "stages": [
            {"port": stage.port, "plugin": stage.plugin, "config": stage.config}
            for stage in spec.enabled_stages()
            if stage.port in INDEX_PORTS
        ],
        "options": {field: options[field] for field in INDEX_OPTION_FIELDS},
    }
    return _digest(payload)


def derive_namespace(spec: PipelineSpec, parts: Mapping[str, Plugin], index_digest: str) -> str:
    """Namespace = corpus + embedding space + index fingerprint. Derived, never configured."""
    embedder = parts.get("embedder")
    if not isinstance(embedder, Embedder):
        return f"{spec.corpus}_{spec.corpus_version}_{index_digest[:8]}"
    return f"{spec.corpus}_{spec.corpus_version}_{embedder.name}_{embedder.dim}_{index_digest[:8]}"


def _stage_key(spec: PipelineSpec, stage: StageRef) -> str:
    """Parts are keyed by port; a second answerer needs a key of its own."""
    if not STAGE_KINDS[stage.port].chained:
        return stage.port
    primary = spec.primary_answerer()
    if stage is primary:
        return stage.port
    return f"{stage.port}:{stage.id or stage.plugin}"


def _digest(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()
