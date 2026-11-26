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
    HitSelection,
    cut_at_boundary,
    escape_structure,
    format_hits,
    select_hits,
    selection_attrs,
)
from .lenient import (
    canonicalize_citation_markers,
    marker_groups,
    resolve_citations_lenient,
)
from .messages import append_history, estimate_messages, user_message
from .prompts import DEFAULT_SYSTEM_PROMPT, default_system_prompt
from .tables import format_tables_for_prompt
from .text import (
    EMPTY_ANSWER,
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
    "DEFAULT_SYSTEM_PROMPT",
    "EMPTY_ANSWER",
    "EMPTY_RESULT",
    "JSON_INSTRUCTION",
    "JSON_INSTRUCTION_THINKING",
    "JSON_SCHEMA",
    "JSON_SCHEMA_THINKING",
    "NATIVE_THINKING_INSTRUCTION",
    "QUOTED_PREFIX",
    "SNIPPET_CHARS",
    "TRUNCATION_MARKER",
    "HitSelection",
    "answer_body",
    "append_history",
    "canonicalize_citation_markers",
    "citation",
    "citation_markers",
    "citing_sentence",
    "cut_at_boundary",
    "default_system_prompt",
    "escape_structure",
    "estimate_messages",
    "format_hits",
    "format_tables_for_prompt",
    "history_citations",
    "json_schema_body",
    "marker_groups",
    "normalize_citations_in_text",
    "parse_verdict",
    "resolve_citations",
    "resolve_citations_lenient",
    "select_hits",
    "selection_attrs",
    "strip_citation_markers",
    "strip_tool_markup",
    "truncate_chars",
    "user_message",
]
