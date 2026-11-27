"""Core must stay free of UI toolkits and ML runtimes: checked in a clean interpreter."""

from __future__ import annotations

import subprocess
import sys

import pytest

FORBIDDEN = ("torch", "litestar", "fastapi", "typer", "rich", "numpy", "sqlalchemy")


@pytest.mark.parametrize("module", FORBIDDEN)
def test_importing_core_does_not_pull_forbidden_dependency(module: str):
    code = f"import sys, ocrrag_core;print('{module}' in sys.modules)"
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "False", f"import ocrrag_core pulls {module}"


def test_core_has_no_app_imports():
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import ocrrag_core, sys;"
            "pre = ('apps', 'services', 'ocrrag_plugin');"
            "print([m for m in sys.modules if m.startswith(pre)])",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "[]"
