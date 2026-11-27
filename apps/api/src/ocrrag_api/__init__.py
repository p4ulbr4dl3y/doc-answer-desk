"""Public surface of the HTTP adapter: one factory, no side effects on import."""

from __future__ import annotations

from .app import create_app
from .auth import AuthMode, AuthSettings
from .edge import EdgeSettings

__all__ = ["AuthMode", "AuthSettings", "EdgeSettings", "create_app"]
