"""Public surface of the HTTP adapter: one factory, no side effects on import."""

from __future__ import annotations

from .app import create_app
from .auth import AuthMode, AuthSettings

__all__ = ["AuthMode", "AuthSettings", "create_app"]
