"""Where the API keeps its on-disk state.

Paths are resolved when a store opens, not at import time, so a test, a supervisor or a
container can point the process at a private directory without reloading modules.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

KEYS_FILE_ENV: Final[str] = "OCRAG_KEYS_FILE"
DEFAULT_KEYS_PATH: Final[Path] = Path.home() / ".local" / "share" / "ocrrag" / "keys.json"
# Job journals are user data too; the directory is relative because it belongs to the
# deployment's working tree, unlike the key file, which belongs to the user.
DEFAULT_JOBS_ROOT: Final[Path] = Path("data/jobs")


def default_keys_path() -> Path:
    """`OCRAG_KEYS_FILE` if set, else the user's data directory."""
    configured = os.environ.get(KEYS_FILE_ENV, "").strip()
    return Path(configured).expanduser() if configured else DEFAULT_KEYS_PATH
