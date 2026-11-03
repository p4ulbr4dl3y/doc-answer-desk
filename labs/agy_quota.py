"""How many teacher calls failed recently, and does it look like a quota.

Prints one line: `calls bad reasons`. Exit 0 always - the shell decides what a number means.

The subscription `agy` runs on is metered over a rolling five-hour window, and the failure is
quiet: `ERROR` rows in the shim log, 502 at the builder, chunks that have to be paid for twice.
"Now" is the newest line in the log rather than the wall clock, because the shim writes UTC and
a timezone mistake here counts every call ever made.
"""

from __future__ import annotations

import argparse
import collections
import datetime
import json
import os
import pathlib

QUOTA_WORDS = (
    "quota",
    "rate limit",
    "429",
    "resource_exhausted",
    "limit reached",
    "limit exceeded",
    "out of credits",
)
# Our own misconfiguration, not the subscription answering: counting it teaches the operator
# to ignore the alarm. The transport lines belong here too - an ssh mux hiccup on our side kept
# "1 not SUCCESS" alive in every window for hours and taught exactly that.
OUR_FAULT = (
    "invalid model selection",
    "not recognized",
    "mux_client_request_session",
    "send fds failed",
    "Connection refused",
    "Connection reset",
    "Timeout",
    "Killed",
    "No such file",
)
# A disabled account is not a quota: no wait fixes it and no retry is allowed to.
BANNED_WORDS = (
    "has been disabled in this account",
    "violation of Terms of Service",
    "PERMISSION_DENIED",
)


def banned(rows: list[dict]) -> int:
    return sum(1 for row in rows if any(w in (row.get("stderr_tail") or "") for w in BANNED_WORDS))


def recent(path: pathlib.Path, minutes: int) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            rows.append({**row, "_at": datetime.datetime.strptime(row["at"], "%Y-%m-%dT%H:%M:%S")})
    if not rows:
        return []
    newest = max(row["_at"] for row in rows)
    return [row for row in rows if (newest - row["_at"]).total_seconds() <= minutes * 60]


def main() -> int:
    parser = argparse.ArgumentParser(prog="agy_quota", description=__doc__.splitlines()[0])
    parser.add_argument(
        "--log",
        type=pathlib.Path,
        default=pathlib.Path(
            os.environ.get("QUOTA_LOG") or pathlib.Path.home() / ".cache/ocrrag/agy/shim.jsonl"
        ),
    )
    parser.add_argument("--minutes", type=int, default=10)
    args = parser.parse_args()
    if not args.log.exists():
        print("0 0 no-log")
        return 0

    rows = [
        row
        for row in recent(args.log, args.minutes)
        if not any(w in (row.get("stderr_tail") or "") for w in OUR_FAULT)
    ]
    bad = [row for row in rows if row.get("status") != "SUCCESS"]
    reasons: collections.Counter[str] = collections.Counter()
    for row in bad:
        tail = (row.get("stderr_tail") or "")[-160:]
        lowered = tail.lower()
        hit = next((word for word in QUOTA_WORDS if word in lowered), "")
        reasons[hit or f"error:{(tail[-60:] or row.get('status', '?')).strip()}"] += 1
    summary = "; ".join(f"{name} x{count}" for name, count in reasons.most_common(3)) or "-"
    print(f"{len(rows)} {len(bad)} {summary}")
    # Printed on the same line so the shell needs no vocabulary of its own to tell a ban from a
    # quota: they have different fixes and different urgencies.
    if banned(rows):
        print(f"banned={banned(rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
