#!/usr/bin/env python3
"""Conventional Commits, header only, <=72 chars. Enforced for humans and agents alike."""

from __future__ import annotations

import re
import sys

TYPES = {
    "feat",
    "fix",
    "docs",
    "style",
    "refactor",
    "perf",
    "test",
    "build",
    "ci",
    "chore",
    "revert",
}
PATTERN = re.compile(r"^(?P<type>[a-z]+)(?:\((?P<scope>[a-z0-9_./-]+)\))?: (?P<subject>.+)$")
MAX = 72


def main(messages: list[str]) -> int:
    bad = 0
    for raw in messages:
        message = raw.strip()
        if not message or message.startswith("#"):
            continue
        for line in message.splitlines():
            if not line.strip():
                continue
            problems = []
            match = PATTERN.match(line)
            if not match:
                problems.append("not 'type(scope): subject'")
            else:
                if match.group("type") not in TYPES:
                    problems.append(f"unknown type {match.group('type')!r}")
                subject = match.group("subject")
                if len(line) > MAX:
                    problems.append(f"{len(line)} chars > {MAX}")
                if subject[:1].isupper():
                    problems.append("subject must be lowercase")
                if subject.endswith("."):
                    problems.append("subject must not end with a period")
            if problems:
                bad += 1
                print(f"commit-lint: {line!r}: {'; '.join(problems)}", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
