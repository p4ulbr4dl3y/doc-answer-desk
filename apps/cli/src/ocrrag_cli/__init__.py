"""Public surface of the CLI package: one entry point, no side effects on import."""

from __future__ import annotations

from .cli import main, version

__all__ = ["main", "version"]
