"""Preflight checks for the test system.

Prints what is available and what will be skipped, so a red `make test-integration`
is never a surprise. Exit code is 0: this is informational, not a gate.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _ok(label: str, detail: str = "") -> None:
    print(f"  [ok]   {label}" + (f" — {detail}" if detail else ""))


def _skip(label: str, detail: str) -> None:
    print(f"  [skip] {label} — {detail}")


def _fail(label: str, detail: str) -> None:
    print(f"  [MISS] {label} — {detail}")


def check_python() -> None:
    print("Python:")
    _ok("python", sys.version.split()[0])
    for mod in ("pytest", "hypothesis", "jinja2", "psycopg", "httpx", "pydantic"):
        if importlib.util.find_spec(mod) is not None:
            _ok(mod)
        else:
            _skip(mod, "not installed")


def check_node() -> None:
    print("Node:")
    node = shutil.which("node")
    npm = shutil.which("npm")
    if node:
        _ok("node", node)
    else:
        _fail("node", "not found")
    if npm:
        _ok("npm", npm)
    else:
        _fail("npm", "not found")


def check_postgres() -> None:
    print("Postgres:")
    host = os.environ.get("OCRAG_DB_ADMIN_DSN", "postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag")
    # crude host/port parse
    try:
        after = host.split("@", 1)[-1]
        hostpart, _, _db = after.partition("/")
        if ":" in hostpart:
            h, p = hostpart.rsplit(":", 1)
        else:
            h, p = hostpart, "5432"
        with socket.create_connection((h, int(p)), timeout=2):
            _ok("postgres", f"{h}:{p}")
    except OSError as exc:
        _fail("postgres", str(exc))
    if shutil.which("psql"):
        _ok("psql", shutil.which("psql") or "")
    else:
        _skip("psql", "not found; make test-integration uses it to bootstrap roles")


def check_models() -> None:
    print("Models (live integration):")
    envs = {
        "OCRAG_LLAMA_SERVER": os.environ.get("OCRAG_LLAMA_SERVER"),
        "OCRAG_GIGA_GGUF": os.environ.get("OCRRAG_GIGA_GGUF"),
        "OCRAG_RERANK_GGUF": os.environ.get("OCRRAG_RERANK_GGUF"),
        "OCRAG_EMBED_URL": os.environ.get("OCRRAG_EMBED_URL"),
        "OCRAG_RERANK_URL": os.environ.get("OCRRAG_RERANK_URL"),
    }
    for name, value in envs.items():
        if value:
            _ok(name, value)
        else:
            _skip(name, "unset")
    mlx = importlib.util.find_spec("mlx")
    if mlx is not None:
        _ok("mlx", "installed")
    else:
        _skip("mlx", "not installed (macOS only)")


def check_web() -> None:
    print("Web:")
    web = ROOT / "apps" / "web"
    if (web / "node_modules").exists():
        _ok("node_modules", "present")
    else:
        _fail("node_modules", "run make ui-deps")


def main() -> int:
    print("ocrrag doctor\n")
    check_python()
    check_node()
    check_postgres()
    check_models()
    check_web()
    print("\nDone. Missing items above become skipped tests, not failures.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
