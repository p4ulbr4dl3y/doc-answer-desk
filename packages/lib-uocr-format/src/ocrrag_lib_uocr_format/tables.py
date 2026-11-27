"""Table markup parsing, re-exported from the core where the IR types live.

The parser itself is `ocrrag_core.tables` (ADR-0031); this module keeps the wire-format
library's public surface stable for the OCR plugins and eval replay that import it here.
"""

from __future__ import annotations

from ocrrag_core.tables import attach_tables, parse_tables

__all__ = ["attach_tables", "parse_tables"]
