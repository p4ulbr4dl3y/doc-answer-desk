"""Where the keys file lives before any store is opened.

Paths are resolved when a store opens, not at import time, so a test, a supervisor or a
container can point the process at a private directory without reloading modules.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

KEYS_FILE_ENV: Final[str] = "OCRAG_KEYS_FILE"
DEFAULT_KEYS_PATH: Final[Path] = Path.home() / ".local" / "share" / "ocrrag" / "keys.json"


def default_keys_path() -> Path:
    """`OCRAG_KEYS_FILE` if set, else the user's data directory."""
    configured = os.environ.get(KEYS_FILE_ENV, "").strip()
    return Path(configured).expanduser() if configured else DEFAULT_KEYS_PATH
