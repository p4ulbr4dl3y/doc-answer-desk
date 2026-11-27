"""`ocrrag-api`: serve the HTTP adapter for one pipeline spec.

ocrrag-api --spec configs/pipeline/default.yaml
ocrrag-api --spec configs/pipeline/production.yaml --sessions data/sessions --port 8080
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from ocrrag_services import DEFAULT_SESSIONS_ROOT

from .app import create_app
from .auth import AuthSettings
from .serve import serve


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    app = create_app(
        spec_path=args.spec,
        sessions_root=args.sessions,
        auth=AuthSettings.from_env(),
        host=args.host,
    )
    serve(app, host=args.host, port=args.port, log_level=args.log_level)
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ocrrag-api",
        description="Serve the ocrrag HTTP API.",
        epilog=(
            "examples:\n"
            "  ocrrag-api --spec configs/pipeline/default.yaml\n"
            "  ocrrag-api --spec configs/pipeline/production.yaml "
            "--sessions data/sessions --port 8080"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--spec", required=True, type=Path, help="pipeline spec (yaml)")
    parser.add_argument(
        "--sessions",
        type=Path,
        default=DEFAULT_SESSIONS_ROOT,
        metavar="DIR",
        help="session journal root (default: data/sessions)",
    )
    parser.add_argument("--host", default="127.0.0.1", help="bind address (default: loopback)")
    parser.add_argument("--port", type=int, default=8000, help="bind port (default: 8000)")
    parser.add_argument(
        "--log-level",
        default="info",
        choices=("critical", "error", "warning", "info", "debug", "trace"),
        help="uvicorn log level",
    )
    return parser


if __name__ == "__main__":
    raise SystemExit(main())
