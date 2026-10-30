"""Stage kinds: the only place that knows how ports compose.

Adding a stage = one entry here + one port + optional rule. No edits to pipeline code.
`requires_before` is soft: an absent optional stage does not block composition.

The table is the single source of truth: the requirement sets and the index membership
are derived from it, so a new stage cannot half-exist in one list and not another.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .errors import ConfigError

if TYPE_CHECKING:
    from .spec import PipelineSpec


@dataclass(frozen=True)
class StageKind:
    port: str
    requires_before: tuple[str, ...] = ()
    # Required to run `ingest()` / `ask()`. Optional stages (connector, contextualizer)
    # and alternative routes (retriever instead of store) are expressed by the rules.
    ingest_required: bool = False
    query_required: bool = False
    # Changes what is stored: chunks, vectors, or the index that holds them. Such a stage
    # is part of the index identity, so changing its config must not reuse an old index.
    index: bool = False
    injects: tuple[str, ...] = ()  # deps handed to setup(); e.g. the search facade


STAGE_KINDS: dict[str, StageKind] = {
    "connector": StageKind("connector"),
    "ocr": StageKind("ocr", ingest_required=True, index=True),
    "chunker": StageKind("chunker", ("ocr",), ingest_required=True, index=True),
    "contextualizer": StageKind("contextualizer", ("chunker",), index=True),
    "embedder": StageKind(
        "embedder", ("contextualizer",), ingest_required=True, query_required=True, index=True
    ),
    "store": StageKind("store", ("embedder",), ingest_required=True, index=True),
    "retriever": StageKind("retriever", ("embedder",)),
    "reranker": StageKind("reranker", ("embedder",)),
    "answerer": StageKind("answerer", ("embedder",), query_required=True, injects=("search",)),
}

INGEST_PORTS: tuple[str, ...] = tuple(
    port for port, kind in STAGE_KINDS.items() if kind.ingest_required
)
QUERY_PORTS: tuple[str, ...] = tuple(
    port for port, kind in STAGE_KINDS.items() if kind.query_required
)
INDEX_PORTS: tuple[str, ...] = tuple(port for port, kind in STAGE_KINDS.items() if kind.index)

# Ports without a stage: they are capabilities a stage may implement and the core may
# require, but they are never composed on their own (a lexical index is part of a store).
CAPABILITY_PORTS: frozenset[str] = frozenset({"lexical"})


def validate_structure(spec: PipelineSpec) -> None:
    """Unknown ports, duplicates and broken ordering fail before any plugin is created."""
    ports = spec.ports()
    earlier: set[str] = set()
    for stage in spec.enabled_stages():
        kind = STAGE_KINDS.get(stage.port)
        if kind is None:
            raise ConfigError(f"unknown stage port {stage.port!r}, known: {sorted(STAGE_KINDS)}")
        if stage.port in earlier:
            raise ConfigError(f"duplicate stage {stage.port!r}")
        for need in kind.requires_before:
            if need in ports and need not in earlier:
                raise ConfigError(f"stage {stage.port!r} must come after {need!r}")
        earlier.add(stage.port)


__all__ = [
    "CAPABILITY_PORTS",
    "INDEX_PORTS",
    "INGEST_PORTS",
    "QUERY_PORTS",
    "STAGE_KINDS",
    "StageKind",
    "validate_structure",
]
