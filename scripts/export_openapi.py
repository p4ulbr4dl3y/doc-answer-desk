"""Export the HTTP schema for the web client.

Routes and DTOs do not depend on plugins, so the schema comes from the app factory with no
registry, no database and no network. `make ui-types` writes this to
`apps/web/openapi.json`; the generated `src/api/schema.d.ts` is committed, so a change in
the pydantic schemas shows up as a diff in the web build (ADR-0030).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from ocrrag_api import create_app

# Never opened: `create_app` reads the spec in its lifespan, and the schema is static.
SPEC = Path("configs/pipeline/default.yaml")


def main() -> None:
    app = create_app(spec_path=SPEC)
    json.dump(
        app.openapi_schema.to_schema(),
        sys.stdout,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    )
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
