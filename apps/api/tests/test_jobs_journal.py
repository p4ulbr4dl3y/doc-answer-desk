"""The file journal against the shared ledger contract (no database, always runs)."""

from __future__ import annotations

import uuid
from pathlib import Path

from ocrrag_api.jobs_conformance import check_job_ledger
from ocrrag_api.jobs_store import FileLedger


async def test_file_ledger_conforms(tmp_path: Path) -> None:
    ledger = FileLedger(tmp_path / "jobs")
    await check_job_ledger(ledger, run=f"it-{uuid.uuid4().hex[:12]}")
