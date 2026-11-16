"""The public vocabulary of durable jobs: ingests and turns.

OCR costs seconds per page and an answer costs a model call, so neither belongs inside a
request: the queue admits the work and answers `202`. The package is split by
responsibility and this module is its public name: `model` says what a job is, `journal`
owns the on-disk format, `registry` admits, runs and resumes the work, `turns` is the one
kind that writes to a dialogue instead of an index. Adapters import from here, so the split
can change without touching them (ADR-0018, ADR-0033, ADR-0117).
"""

from __future__ import annotations

from .admission import MAX_PENDING_JOBS
from .backend import open_jobs_ledger
from .journal import JOURNAL_VERSION
from .model import (
    MAX_INGEST_JOBS,
    MAX_JOBS,
    MAX_TURN_JOBS,
    TERMINAL_STATES,
    AskTurn,
    IngestKind,
    Job,
    JobDomain,
    JobErrorCode,
    JobKind,
    JobNotCancellable,
    JobNotRetryable,
    JobQueueFull,
    JobRetryActive,
    JobState,
    JobUnit,
    JobUnitConflict,
    JobUnitNotFound,
    TurnRunning,
    UnitState,
    classify_job_error,
)
from .registry import (
    MAX_ATTEMPTS,
    MAX_PENDING_TURNS,
    JobRegistry,
)
from .store import DEFAULT_JOBS_ROOT, FileLedger, JobLedger, LeaseLost
from .turns import MAX_REPLAY_CHARS, TurnWatch
from .unit_ops import UnitView, unit_views

__all__ = [
    "DEFAULT_JOBS_ROOT",
    "JOURNAL_VERSION",
    "MAX_ATTEMPTS",
    "MAX_INGEST_JOBS",
    "MAX_JOBS",
    "MAX_PENDING_JOBS",
    "MAX_PENDING_TURNS",
    "MAX_REPLAY_CHARS",
    "MAX_TURN_JOBS",
    "TERMINAL_STATES",
    "AskTurn",
    "FileLedger",
    "IngestKind",
    "Job",
    "JobDomain",
    "JobErrorCode",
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
    "TurnRunning",
    "TurnWatch",
    "UnitState",
    "UnitView",
    "classify_job_error",
    "open_jobs_ledger",
    "unit_views",
]
