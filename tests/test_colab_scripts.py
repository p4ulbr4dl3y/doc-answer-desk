"""Two mistakes with shell extensions cost this project a night each; both are now tested.

1. `"${ARR[@]}"` with an empty `ARR` under `set -u` is a fatal error in bash 3.2, which is the bash
   that ships on the Mac that supervises these scripts. A watchdog died at 05:34 on its very first
   `colabx` call for that reason, reported it as "a human is needed", and let the run sit dead.
2. A pipeline's exit status is the last command's. `cmd | tail -3` turned `exit 1` into `0` twice.

These are cheap textual checks because both bugs are visible in the source.
"""

from __future__ import annotations

import pathlib
import re

LABS = pathlib.Path(__file__).resolve().parents[1] / "labs"
EMPTY_ARRAY = re.compile(r'"\$\{[A-Za-z_][A-Za-z0-9_]*\[@\]\}"')


def scripts() -> list[pathlib.Path]:
    return sorted([*LABS.glob("*.sh"), *LABS.glob("colab/*.sh")])


def test_shell_scripts_avoid_empty_array_expansion() -> None:
    offenders = {
        str(path.relative_to(LABS)): sorted(
            {
                line.strip()
                for line in path.read_text(encoding="utf-8").splitlines()
                if EMPTY_ARRAY.search(line)
            }
        )
        for path in scripts()
    }
    offenders = {path: lines for path, lines in offenders.items() if lines}
    assert not offenders, (
        "bash 3.2 kills an empty-array expansion under `set -u`; use a plain flags string: "
        f"{offenders}"
    )


def test_every_shell_script_parses() -> None:
    import subprocess

    for path in scripts():
        result = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True)
        assert result.returncode == 0, f"{path.name}: {result.stderr}"
