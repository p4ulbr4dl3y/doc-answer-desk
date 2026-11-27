"""Public surface of the shared chat client."""

from __future__ import annotations

from .client import (
    CHAT_PATH,
    ChatClient,
    Delta,
    Reply,
    ToolCall,
    Usage,
    accumulate_stream,
    chat_path_for,
)

__all__ = [
    "CHAT_PATH",
    "ChatClient",
    "Delta",
    "Reply",
    "ToolCall",
    "Usage",
    "accumulate_stream",
    "chat_path_for",
]
