"""What a pipeline says about itself: its identity, its stages, and its limits.

`/info` and the CLI's header both print this, and neither should re-derive it. It lives
apart from the facade because it is a read of the spec, not a feature of the service: the
facade had thirty lines of it between the lifecycle and the first ingest call.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .keys import DEFAULT_KEY_TTL_DAYS, max_key_ttl_days
from .views import KeyTtlDays, PipelineInfo, StageInfo

if TYPE_CHECKING:
    from .service import PipelineService


def describe(service: PipelineService) -> PipelineInfo:
    """Public identity of the pipeline: no plugin internals, no config secrets."""
    described = service._pipeline.description()
    return PipelineInfo(
        corpus=described.corpus,
        corpus_version=described.corpus_version,
        namespace=described.namespace,
        index_hash=described.index_hash,
        pipeline_hash=described.pipeline_hash,
        stages=tuple(StageInfo(port=stage.port, plugin=stage.plugin) for stage in described.stages),
        escalation=described.escalation,
        ocr_thorough=described.ocr_thorough,
        key_ttl=KeyTtlDays(
            # The default is what an issued key gets; the max is what a form may offer.
            default=min(DEFAULT_KEY_TTL_DAYS, max_key_ttl_days()),
            max=max_key_ttl_days(),
        ),
    )


__all__ = ["describe"]
