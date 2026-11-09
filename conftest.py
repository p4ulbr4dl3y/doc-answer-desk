"""Isolation every test inherits: a private HOME, a private data root, a private CWD.

The API keeps credentials in `~/.local/share/ocrrag/keys.json` and corrected pages next to
them; the service keeps uploads, page renders, sessions and jobs under `data/` relative to
the working directory. A test that reaches either writes into the developer's real state
and can read another test's leftovers back. One autouse fixture removes both paths:
`HOME` and the `OCRAG_*` file overrides point at `tmp_path`, and the process runs there too,
so every relative `data/...` default lands inside the test's own directory.
"""

from __future__ import annotations

from pathlib import Path

import pytest

# Captured before the autouse fixture replaces HOME: the proof test needs the ambient home
# to show that nothing was written there.
REAL_HOME = Path.home()


@pytest.fixture(autouse=True)
def isolated_test_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Give every test its own HOME, data root and working directory."""
    home = tmp_path / "home"
    data = home / ".local" / "share" / "ocrrag"
    data.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local" / "share"))
    monkeypatch.setenv("OCRAG_KEYS_FILE", str(data / "keys.json"))
    monkeypatch.setenv("OCRAG_LAYOUTS_FILE", str(data / "layouts.json"))
    for var in (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.chdir(tmp_path)


@pytest.fixture(scope="session")
def real_home() -> Path:
    """The HOME the test process started with, before any fixture redirected it."""
    return REAL_HOME
