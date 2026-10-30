"""Typed errors. Core decides retry/fallback by type, never by message text."""

from __future__ import annotations


class OcrRagError(Exception):
    """Base for every domain error."""


class ConfigError(OcrRagError):
    """Pipeline spec is incomplete or contradictory."""


class PluginNotFound(OcrRagError):
    pass


class PluginLoadError(OcrRagError):
    pass


class ProtocolMismatch(OcrRagError):
    """Plugin does not satisfy the port: bad version, missing member, wrong settings model."""


class CapabilityMismatch(OcrRagError):
    """Requested options are not supported by the plugins in this pipeline."""


# --- side effect errors, safe to retry unless stated otherwise -----------------


class DeadlineExceeded(OcrRagError):
    """The stage blew its budget. Not retried: a bigger budget or a faster plugin is needed."""


class TransientError(OcrRagError):
    """Retryable: timeout, throttling, connection reset."""


class PermanentError(OcrRagError):
    """Not retryable: unsupported input, auth, corrupt document."""


class UnsupportedFormat(PermanentError):
    pass


class OcrTimeout(TransientError):
    pass


class OcrFailed(PermanentError):
    pass


class StoreUnavailable(TransientError):
    pass


class EmbedFailed(PermanentError):
    """The embedder cannot produce a vector for this input: wrong shape, wrong dim, 4xx."""


class ContextFailed(PermanentError):
    """The contextualizer broke the chunk contract: dropped, reordered or renamed chunks."""


class LlmFailed(TransientError):
    pass


class ContextOverflow(PermanentError):
    """The prompt does not fit the model window. A plugin must shrink it, not retry blindly."""
