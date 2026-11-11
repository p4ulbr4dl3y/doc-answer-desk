"""The public vocabulary of durable ingest jobs.

OCR costs seconds per page, so `POST /ingest` cannot run inside a request: it queues work
and answers `202`. The package is split by responsibility and this module is its public
name: `model` says what a job is, `journal` owns the on-disk format, `registry` admits,
runs and resumes the work. Adapters import from here, so the split can change without
touching them (ADR-0018, ADR-0033).
"""

from __future__ import annotations

from .backend import open_jobs_ledger
from .journal import JOURNAL_VERSION
from .model import (
    TERMINAL_STATES,
    Job,
    JobKind,
    JobNotCancellable,
    JobNotRetryable,
    JobQueueFull,
    JobRetryActive,
    JobState,
    JobUnit,
    JobUnitConflict,
    JobUnitNotFound,
    UnitState,
)
from .registry import (
    MAX_ATTEMPTS,
    MAX_JOBS,
    MAX_PENDING_JOBS,
    JobRegistry,
)
from .store import DEFAULT_JOBS_ROOT, FileLedger, JobLedger, LeaseLost
from .unit_ops import UnitView, unit_views

__all__ = [
    "DEFAULT_JOBS_ROOT",
    "JOURNAL_VERSION",
    "MAX_ATTEMPTS",
    "MAX_JOBS",
    "MAX_PENDING_JOBS",
    "TERMINAL_STATES",
    "FileLedger",
    "Job",
    "JobKind",
    "JobLedger",
    "JobNotCancellable",
    "JobNotRetryable",
    "JobQueueFull",
    "JobRegistry",
    "JobRetryActive",
    "JobState",
    "JobUnit",
    "JobUnitConflict",
    "JobUnitNotFound",
    "LeaseLost",
    "UnitState",
    "UnitView",
    "open_jobs_ledger",
    "unit_views",
]
