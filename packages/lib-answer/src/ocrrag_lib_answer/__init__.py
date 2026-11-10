"""Answer plumbing shared by answerer plugins.

No port, no transport, no loop. A plugin that retrieves chunks and asks a model to answer
from them needs the same three things: a compact block per hit, markers resolved against
what the model actually saw, and a structural refusal signal. Duplicating them in every
answerer makes the two copies drift, and a plugin may not import another plugin (ARCH003).
"""

from .citations import (
    CITATION_RE,
    SNIPPET_CHARS,
    answer_body,
    citation,
    citation_markers,
    citing_sentence,
    history_citations,
    normalize_citations_in_text,
    resolve_citations,
    strip_citation_markers,
)
from .hits import (
    EMPTY_RESULT,
    QUOTED_PREFIX,
    TRUNCATION_MARKER,
    cut_at_boundary,
    escape_structure,
    format_hits,
    select_hits,
)
from .messages import append_history, estimate_messages, user_message
from .tables import format_tables_for_prompt
from .text import (
    DENIAL_RE,
    EMPTY_ANSWER,
    MISSING_INFO_RE,
    REFUSAL_RE,
    has_denial,
    opens_with_denial,
    refusal,
    strip_tool_markup,
    truncate_chars,
)
from .verdict import (
    JSON_INSTRUCTION,
    JSON_INSTRUCTION_THINKING,
    JSON_SCHEMA,
    JSON_SCHEMA_THINKING,
    NATIVE_THINKING_INSTRUCTION,
    json_schema_body,
    parse_verdict,
)

__all__ = [
    "CITATION_RE",
    "DENIAL_RE",
    "EMPTY_ANSWER",
    "EMPTY_RESULT",
    "JSON_INSTRUCTION",
    "JSON_INSTRUCTION_THINKING",
    "JSON_SCHEMA",
    "JSON_SCHEMA_THINKING",
    "MISSING_INFO_RE",
    "NATIVE_THINKING_INSTRUCTION",
    "QUOTED_PREFIX",
    "REFUSAL_RE",
    "SNIPPET_CHARS",
    "TRUNCATION_MARKER",
    "answer_body",
    "append_history",
    "citation",
    "citation_markers",
    "citing_sentence",
    "cut_at_boundary",
    "escape_structure",
    "estimate_messages",
    "format_hits",
    "format_tables_for_prompt",
    "has_denial",
    "history_citations",
    "json_schema_body",
    "normalize_citations_in_text",
    "opens_with_denial",
    "parse_verdict",
    "refusal",
    "resolve_citations",
    "select_hits",
    "strip_citation_markers",
    "strip_tool_markup",
    "truncate_chars",
    "user_message",
]
