"""Stage kinds: the only place that knows how ports compose.

Adding a stage = one entry here + one port + optional rule. No edits to pipeline code.
`requires_before` is soft: an absent optional stage does not block composition.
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
    ingest: bool = False
    query: bool = False
    injects: tuple[str, ...] = ()  # deps handed to setup(); e.g. the search facade


STAGE_KINDS: dict[str, StageKind] = {
    "connector": StageKind("connector", (), ingest=True),
    "ocr": StageKind("ocr", (), ingest=True),
    "chunker": StageKind("chunker", ("ocr",), ingest=True),
    "contextualizer": StageKind("contextualizer", ("chunker",), ingest=True),
    "embedder": StageKind("embedder", ("contextualizer",), ingest=True, query=True),
    "store": StageKind("store", ("embedder",), ingest=True, query=True),
    "retriever": StageKind("retriever", ("embedder",), query=True),
    "reranker": StageKind("reranker", ("embedder",), query=True),
    "answerer": StageKind("answerer", ("embedder",), query=True, injects=("search",)),
}

INGEST_PORTS: tuple[str, ...] = ("ocr", "chunker", "embedder", "store")
QUERY_PORTS: tuple[str, ...] = ("embedder", "answerer")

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
