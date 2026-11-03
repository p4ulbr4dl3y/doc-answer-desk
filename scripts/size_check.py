"""Size gate: a god file may not grow, and no new one may appear (ADR-0047).

The budget is not a style opinion about long files. A file that keeps several reasons to
change (HTTP resource, SQL schema, use case) hides coupling that the import rules cannot
see. `scripts/size_baseline.json` records the files that were over the limit when the gate
landed; lowering an entry is always safe, raising one is a reviewable decision.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = Path(__file__).with_name("size_baseline.json")
LIMIT = 500
SOURCES = (
    "packages/*/src",
    "services/src",
    "apps/*/src",
    "scripts",
)


def source_files() -> list[Path]:
    files: list[Path] = []
    for pattern in SOURCES:
        for root in sorted(ROOT.glob(pattern)):
            files.extend(path for path in root.rglob("*.py") if "__pycache__" not in path.parts)
    return sorted(files)


def sizes() -> dict[str, int]:
    counted: dict[str, int] = {}
    for path in source_files():
        lines = len(path.read_text(encoding="utf-8").splitlines())
        if lines >= LIMIT:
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
        print(f"size-check: wrote {len(current)} entries")
        return 0

    errors: list[str] = []
    for path, lines in sorted(current.items()):
        previous = baseline.get(path)
        if previous is None:
            errors.append(f"{path}: {lines} lines, over {LIMIT} and not in the baseline")
        elif lines > previous:
            errors.append(f"{path}: {lines} lines, baseline is {previous} - split, do not grow")
    for path, previous in sorted(baseline.items()):
        if current.get(path) is None:
            errors.append(f"{path}: baseline has {previous}, file is gone or under {LIMIT}")
        elif current[path] < previous:
            errors.append(f"{path}: {current[path]} lines, baseline still says {previous}")
    for error in errors:
        print(f"size-check: {error}")
    if errors:
        print("size-check: run `make size-baseline` only when the growth is the point")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
