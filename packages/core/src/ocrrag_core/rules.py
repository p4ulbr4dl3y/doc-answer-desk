"""Compatibility rules as a table, not as an if-ladder in pipeline code.

Each rule is a small object with `apply(spec, parts)`; adding a check = appending here
plus one test. Rules run at build time in two phases:

- `before_setup` - only needs declarations (capabilities, stage list, options);
- `after_setup` - needs values produced by `setup()` (e.g. a store's `dim`).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, Protocol

from .errors import CapabilityMismatch
from .ports import Answerer, Embedder, LexicalIndex, OcrEngine, Plugin, Store
from .spec import PipelineSpec
from .stage_kinds import INGEST_PORTS, QUERY_PORTS

RulePhase = Literal["before_setup", "after_setup"]


class Rule(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def phase(self) -> RulePhase: ...

    def apply(self, spec: PipelineSpec, parts: Mapping[str, Plugin]) -> None: ...


@dataclass(frozen=True)
class IngestCompleteness:
    name: str = "ingest-completeness"
    phase: RulePhase = "before_setup"

    def apply(self, spec: PipelineSpec, parts: Mapping[str, Plugin]) -> None:
        # Ingest is opt-in: a query-only pipeline (store + embedder + answerer) is legal.
        ingest_only = {"connector", "ocr", "chunker"}
        if not ingest_only & set(parts):
            return
        missing = [port for port in INGEST_PORTS if port not in parts]
        if missing:
            raise CapabilityMismatch(f"ingest pipeline is incomplete, missing stages: {missing}")


@dataclass(frozen=True)
class QueryCompleteness:
    name: str = "query-completeness"
    phase: RulePhase = "before_setup"

    def apply(self, spec: PipelineSpec, parts: Mapping[str, Plugin]) -> None:
        if "answerer" not in parts:
            return
        missing = [port for port in QUERY_PORTS if port not in parts]
        if missing:
            raise CapabilityMismatch(f"query pipeline is incomplete, missing stages: {missing}")
        if "store" not in parts and "retriever" not in parts:
            raise CapabilityMismatch("query pipeline needs a 'store' or a 'retriever'")


@dataclass(frozen=True)
class DimMatch:
    name: str = "dim-match"
    phase: RulePhase = "after_setup"

    def apply(self, spec: PipelineSpec, parts: Mapping[str, Plugin]) -> None:
        embedder = parts.get("embedder")
        store = parts.get("store")
        if embedder is None or store is None:
            return
        if not isinstance(embedder, Embedder) or not isinstance(store, Store):
            raise CapabilityMismatch("dim-match needs a real embedder and store")
        if embedder.dim != store.dim:
            raise CapabilityMismatch(
                f"embedder:{embedder.name} dim={embedder.dim} != store:{store.name} dim={store.dim}"
            )


@dataclass(frozen=True)
class HybridNeedsLexical:
    name: str = "hybrid-needs-lexical"
    phase: RulePhase = "before_setup"

    def apply(self, spec: PipelineSpec, parts: Mapping[str, Plugin]) -> None:
        store = parts.get("store")
        if spec.options.retrieve.mode != "hybrid" or store is None:
            return
        if parts.get("retriever") is not None:
            return
        if not isinstance(store, LexicalIndex):
            raise CapabilityMismatch(
                f"store:{store.name}: retrieve.mode=hybrid needs a LexicalIndex implementation"
            )


@dataclass(frozen=True)
class OcrOptionsSupported:
    name: str = "ocr-options-supported"
    phase: RulePhase = "before_setup"

    def apply(self, spec: PipelineSpec, parts: Mapping[str, Plugin]) -> None:
        ocr = parts.get("ocr")
        if ocr is None:
            return
        if not isinstance(ocr, OcrEngine):
            raise CapabilityMismatch("ocr-options-supported needs a real OCR engine")
        caps = ocr.capabilities
        opts = spec.options
        if opts.ocr.bbox and not caps.bbox:
            raise CapabilityMismatch(f"ocr:{ocr.name}: bbox requested, not supported")
        if opts.ocr.tables and not caps.tables:
            raise CapabilityMismatch(f"ocr:{ocr.name}: tables requested, not supported")
        requested = [lang for lang in opts.ocr.languages if lang != "*"]
        if "*" not in caps.languages and any(lang not in caps.languages for lang in requested):
            raise CapabilityMismatch(
                f"ocr:{ocr.name}: languages {requested} not in {caps.languages}"
            )
        if "chunker" in parts and opts.chunk.respect_layout and not caps.layout:
            raise CapabilityMismatch(
                f"ocr:{ocr.name}: chunker.respect_layout=true but OCR has no layout"
            )


@dataclass(frozen=True)
class ContextFits:
    name: str = "context-fits"
    phase: RulePhase = "before_setup"

    def apply(self, spec: PipelineSpec, parts: Mapping[str, Plugin]) -> None:
        # Every answerer in the chain is checked: an escalation target with a smaller
        # window would fail only on the second, deeper call, after the first answer was
        # already paid for.
        for key, answerer in parts.items():
            if key != "answerer" and not key.startswith("answerer:"):
                continue
            if not isinstance(answerer, Answerer):
                raise CapabilityMismatch(f"context-fits needs a real answerer, got {key}")
            window = _int_or_none(answerer.capabilities.extra.get("context_window"))
            if window is None:
                continue
            estimate = spec.options.retrieve.k * spec.options.chunk.max_tokens
            if estimate > window:
                raise CapabilityMismatch(
                    f"answerer:{answerer.name}: k*max_tokens={estimate} exceeds context {window}"
                )


RULES: tuple[Rule, ...] = (
    IngestCompleteness(),
    QueryCompleteness(),
    DimMatch(),
    HybridNeedsLexical(),
    OcrOptionsSupported(),
    ContextFits(),
)


def check_rules(
    spec: PipelineSpec,
    parts: Mapping[str, Plugin],
    *,
    phase: RulePhase = "before_setup",
) -> None:
    for rule in RULES:
        if rule.phase == phase:
            rule.apply(spec, parts)


def _int_or_none(raw: str | None) -> int | None:
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        return None
