"""The public vocabulary of durable ingest jobs.

OCR costs seconds per page, so `POST /ingest` cannot run inside a request: it queues work
and answers `202`. The package is split by responsibility and this module is its public
name: `jobs_model` says what a job is, `journal` owns the on-disk format, `job_registry`
admits, runs and resumes the work. Adapters import from here, so the split can change
without touching them (ADR-0018, ADR-0033).
"""

from __future__ import annotations

from .job_registry import (
    DEFAULT_JOBS_ROOT,
    MAX_ATTEMPTS,
    MAX_JOBS,
    MAX_PENDING_JOBS,
    JobRegistry,
)
from .jobs_model import (
    TERMINAL_STATES,
    Job,
    JobKind,
    JobNotCancellable,
    JobNotRetryable,
    JobQueueFull,
    JobRetryActive,
    JobState,
    JobUnit,
    UnitState,
)
from .journal import JOURNAL_VERSION

__all__ = [
    "DEFAULT_JOBS_ROOT",
    "JOURNAL_VERSION",
    "MAX_ATTEMPTS",
    "MAX_JOBS",
    "MAX_PENDING_JOBS",
    "TERMINAL_STATES",
    "Job",
    "JobKind",
    "JobNotCancellable",
    "JobNotRetryable",
    "JobQueueFull",
    "JobRegistry",
    "JobRetryActive",
    "JobState",
    "JobUnit",
    "UnitState",
]
