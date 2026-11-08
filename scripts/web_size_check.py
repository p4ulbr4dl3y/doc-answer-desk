"""Web size gate: a screen or a data module may not become a god file again (ADR-0060).

The backend has the same rule (`scripts/size_check.py`): a file that keeps several reasons
to change hides coupling that the import boundaries cannot see. The web is younger and its
limit is tighter, because a route file has no reason to be long once hooks and pure rules
live where they belong.

`scripts/web_size_baseline.json` records the files that were already over the limit when
the gate landed. Lowering an entry is always safe; raising one is a reviewable decision, and
`--write` is the only way to make it.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Final

ROOT = Path(__file__).resolve().parents[1]
BASELINE = Path(__file__).with_name("web_size_baseline.json")
SOURCE = ROOT / "apps" / "web" / "src"

# A screen, a hook module or a data file. Tests are allowed to be longer: a test file is a
# list of cases, not a second reason to change.
LIMIT = 400
TEST_LIMIT = 600
# Both are written by `make ui-types`; neither is a reason to change, so neither is counted.
GENERATED: Final = ("api/schema.d.ts", "lib/wire.ts")


def is_test(path: Path) -> bool:
    return path.name.endswith((".test.ts", ".test.tsx"))


def source_files() -> list[Path]:
    files = [
        path for path in SOURCE.rglob("*") if path.is_file() and path.suffix in {".ts", ".tsx"}
    ]
    return sorted(path for path in files if path.relative_to(SOURCE).as_posix() not in GENERATED)


def limit_for(path: Path) -> int:
    return TEST_LIMIT if is_test(path) else LIMIT


def sizes() -> dict[str, int]:
    counted: dict[str, int] = {}
    for path in source_files():
        lines = len(path.read_text(encoding="utf-8").splitlines())
        if lines > limit_for(path):
            counted[path.relative_to(ROOT).as_posix()] = lines
    return counted


def load_baseline() -> dict[str, int]:
    if not BASELINE.exists():
        return {}
    payload = json.loads(BASELINE.read_text(encoding="utf-8"))
    return {str(path): int(lines) for path, lines in payload.items()}


def main(argv: list[str]) -> int:
    current = sizes()
    baseline = load_baseline()
    if "--write" in argv:
        BASELINE.write_text(json.dumps(current, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"web-size-check: wrote {len(current)} entries")
        return 0

    errors: list[str] = []
    for path, lines in sorted(current.items()):
        limit = limit_for(ROOT / path)
        previous = baseline.get(path)
        if previous is None:
            errors.append(f"{path}: {lines} lines, over {limit} and not in the baseline")
        elif lines > previous:
            errors.append(f"{path}: {lines} lines, baseline is {previous} - split, do not grow")
    for path, previous in sorted(baseline.items()):
        if current.get(path) is None:
            errors.append(f"{path}: baseline has {previous}, file is gone or under its limit")
        elif current[path] < previous:
            errors.append(f"{path}: {current[path]} lines, baseline still says {previous}")
    for error in errors:
        print(f"web-size-check: {error}")
    if errors:
        print("web-size-check: run `make web-size-baseline` after a real shrink")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
