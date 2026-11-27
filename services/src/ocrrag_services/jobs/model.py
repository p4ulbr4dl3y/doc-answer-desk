"""What a job is: its states, its ledger and the words the adapter reports it in.

Split from the registry so the journal, the HTTP DTOs and the worker share one model
without importing each other. Nothing here touches disk or schedules work.
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Final

from ocrrag_core import OcrRagError, PermanentError, TransientError, file_label

from ..principal import Principal
from ..views import IngestReport

# A local client does not need an unbounded history; the newest jobs are the useful ones.
# The window is counted per domain (ADR-0120 §3): a person who asked two hundred questions
# has not pushed their documents out of the queue, and vice versa. The two may diverge;
# keeping one number today is a statement that neither needs its own yet.
MAX_JOBS = 100
MAX_INGEST_JOBS = MAX_JOBS
MAX_TURN_JOBS = MAX_JOBS


class JobState(StrEnum):
    queued = "queued"
    running = "running"
    done = "done"
    # Some units finished, some failed permanently: the index moved, but not completely.
    partial = "partial"
    failed = "failed"
    cancelled = "cancelled"


class UnitState(StrEnum):
    pending = "pending"
    running = "running"
    done = "done"
    failed = "failed"
    # Taken back by the person who queued it, before it reached the index (ADR-0092). Not
    # a failure and not work left over: a retry does not bring it back.
    skipped = "skipped"


# A finished job is history; an unfinished one is work someone is still waiting for.
TERMINAL_STATES: Final[frozenset[JobState]] = frozenset(
    {JobState.done, JobState.partial, JobState.failed, JobState.cancelled}
)


class JobDomain(StrEnum):
    """Who the work belongs to: an ingest of documents, or one question in a dialogue.

    The domain decides the promises, not the mechanism: both domains share one ledger,
    one lease and one recovery, while the list, the history window, the admission budget,
    the lane, the observation and the permission to stop are the domain's own (ADR-0120).
    """

    ingest = "ingest"
    turn = "turn"


class JobKind(StrEnum):
    """What a job was asked to ingest; the client supplies the words for each kind."""

    upload = "upload"
    sources = "sources"
    paths = "paths"
    corpus = "corpus"
    # One stored document read again: not an ingest, and the client says so differently —
    # it replaced a machine reading instead of adding documents to the index (ADR-0044).
    reread = "reread"
    batch = "batch"
    # One question for the dialogue journal. A turn is a job because the answer belongs to
    # the dialogue, not to the connection that asked for it: closing a tab or losing a
    # follower must not throw the work away (ADR-0117).
    ask = "ask"


class IngestKind(StrEnum):
    """The kinds a document job can have: what the queue may name, and nothing else.

    `ask` is deliberately absent. A turn is a job, but it is not a queue entry, and the
    type that crosses the wire cannot describe one (ADR-0121): the web vocabulary is
    generated from this enum, so a leak becomes a type error instead of a review comment.
    """

    upload = "upload"
    sources = "sources"
    paths = "paths"
    corpus = "corpus"
    reread = "reread"
    batch = "batch"


@dataclass(frozen=True)
class AskTurn:
    """What a queued turn asks, and where its answer goes.

    The dialogue id, the question and the retrieval window travel with the job so that
    whoever runs it — this process or a worker on another node — asks the same question
    against the same evidence, and the answer lands in the same append-only journal.
    """

    session_id: str
    query: str
    k: int | None = None
    candidates: int | None = None
    max_per_document: int | None = None
    escalation: bool = False
    document_ids: tuple[str, ...] = ()


class TurnRunning(Exception):
    """The dialogue already has a turn in flight; answers are read in order (ADR-0117)."""


class JobNotCancellable(Exception):
    """The job reached a terminal state before the cancel arrived."""


class JobNotRetryable(Exception):
    """The job is not in a state whose unfinished work can be retried."""


class JobUnitNotFound(Exception):
    """The job has no unit at that position."""


class JobUnitConflict(Exception):
    """The unit is past the point where the request makes sense: read, failed, finished."""


class JobRetryActive(Exception):
    """A retry of the same job is already queued or running."""


class JobQueueFull(Exception):
    """The queue already holds as many unfinished jobs as this node admits.

    One worker means a queue is a promise about *when*, so an unbounded one is a promise
    nobody can keep. A caller is refused at submission, before any bytes are staged.
    """


def retry_units(parent: Job, unit: int | None) -> list[JobUnit]:
    """The parent's unfinished units, as new ones with the names they had.

    Successful OCR is not paid for twice, and a cancelled job resumes where it stopped.
    `unit` narrows the retry to one file of the parent.
    """
    return [
        JobUnit(key=each.key, label=each.label)
        for index, each in enumerate(parent.units)
        if each.state in (UnitState.failed, UnitState.pending, UnitState.running)
        and unit in (None, index)
    ]


def retry_child(parent: Job, units: list[JobUnit]) -> Job:
    """A new job over the parent's unfinished work; the parent never mutates.

    A finished job is history, not a paused job: reopening it would erase the difference
    between what was attempted and what the client sees now. The copies are deep for the
    fields a child may still edit.
    """
    return Job(
        id=secrets.token_hex(6),
        principal=parent.principal,
        paths=parent.paths,
        sources=parent.sources,
        source_titles=dict(parent.source_titles),
        title_requested=dict(parent.title_requested),
        upload_id=parent.upload_id,
        upload_name=parent.upload_name,
        upload_title=parent.upload_title,
        upload_items=parent.upload_items,
        reread_id=parent.reread_id,
        reread_label=parent.reread_label,
        reread_thorough=parent.reread_thorough,
        batch_action=parent.batch_action,
        batch_ids=parent.batch_ids,
        batch_labels=parent.batch_labels,
        batch_attrs=dict(parent.batch_attrs),
        retry_of=parent.id,
        total=len(units) if units else None,
        units=units,
    )


def _now() -> datetime:
    return datetime.now(UTC)


class JobErrorCode(StrEnum):
    """Structured failure category so UIs need not parse raw English exception strings."""

    none = ""
    password_protected = "password_protected"
    unsupported_format = "unsupported_format"
    empty_document = "empty_document"
    too_large = "too_large"
    not_found = "not_found"
    interrupted = "interrupted"
    transient = "transient"
    permanent = "permanent"
    internal = "internal"
    unknown = "unknown"


_PASSWORD_RE: Final = re.compile(r"password|encrypted", re.IGNORECASE)
_UNSUPPORTED_RE: Final = re.compile(
    r"unsupported|not supported|media type|unknown format", re.IGNORECASE
)
_EMPTY_RE: Final = re.compile(r"no pages|is empty|empty (?:file|document)", re.IGNORECASE)
_TOO_LARGE_RE: Final = re.compile(r"too large|too many pages|exceeds", re.IGNORECASE)
_NOT_FOUND_RE: Final = re.compile(
    r"not found|no such file|is gone|файл больше не хранится", re.IGNORECASE
)
_INTERRUPTED_RE: Final = re.compile(r"^interrupted(?: \d+ times)?", re.IGNORECASE)


def _match_error_message(message: str) -> JobErrorCode | None:
    if _PASSWORD_RE.search(message):
        return JobErrorCode.password_protected
    if _UNSUPPORTED_RE.search(message):
        return JobErrorCode.unsupported_format
    if _EMPTY_RE.search(message):
        return JobErrorCode.empty_document
    if _TOO_LARGE_RE.search(message):
        return JobErrorCode.too_large
    if _NOT_FOUND_RE.search(message):
        return JobErrorCode.not_found
    if _INTERRUPTED_RE.search(message):
        return JobErrorCode.interrupted
    return None


def classify_job_error(
    error: str | None = None, *, exc: BaseException | None = None
) -> JobErrorCode:
    """Map a Python exception or persisted error text onto a closed `JobErrorCode`."""
    if exc is not None:
        matched = _match_error_message(str(exc))
        if matched is not None:
            return matched
        if isinstance(exc, TransientError):
            return JobErrorCode.transient
        if isinstance(exc, PermanentError):
            return JobErrorCode.permanent
        if type(exc).__name__ == "DocumentNotFound":
            return JobErrorCode.not_found
        if isinstance(exc, OcrRagError):
            return JobErrorCode.unknown
        return JobErrorCode.internal
    line = (error or "").strip()
    if not line:
        return JobErrorCode.none
    matched = _match_error_message(line)
    if matched is not None:
        return matched
    kind = line.split(":", 1)[0].strip()
    if kind == "TransientError":
        return JobErrorCode.transient
    if kind == "PermanentError":
        return JobErrorCode.permanent
    if line.startswith("internal error"):
        return JobErrorCode.internal
    return JobErrorCode.unknown


def _describe(exc: BaseException) -> str:
    """A failure belongs to the job, so keep the type that tells a client how to react."""
    return f"{type(exc).__name__}: {exc}"


def _unit_error(exc: PermanentError) -> str:
    """A missing upload blob has one useful instruction: send the file again."""
    if str(exc).startswith("blob ") and str(exc).endswith(" is gone"):
        return "Файл больше не хранится на сервере. Загрузите его заново."
    return _describe(exc)


@dataclass
class JobUnit:
    """One document's place in a job, durable across restarts.

    A unit is the recovery boundary: OCR is not checkpointed page by page, because a
    document write is atomic and idempotent. The ledger says which files still need work,
    so a retry never pays for a successful OCR twice (ADR-0037).
    """

    key: str
    label: str
    state: UnitState = UnitState.pending
    attempts: int = 0
    error: str | None = None
    error_code: JobErrorCode = JobErrorCode.none
    document_id: str = ""


@dataclass
class Job:
    id: str
    principal: Principal
    paths: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()
    # Names typed for connector entries before the job was queued, by uri: the same data an
    # upload item carries, kept on the job so a retry and a restart name the file the same
    # way (ADR-0090). Sparse: an entry nobody named is not a key.
    source_titles: dict[str, str] = field(default_factory=dict)
    # An upload names bytes already staged on disk; the name and title travel with the job
    # so a restart does not lose the file name the client sent (ADR-0033).
    upload_id: str = ""
    upload_name: str = ""
    upload_title: str = ""
    upload_items: tuple[tuple[str, str, str], ...] = ()
    # A re-read names a document that is already in the index, and the label it was shown
    # under: the card must say "Парадигма победы", not a content hash.
    reread_id: str = ""
    reread_label: str = ""
    # A person asked for the thorough reading (ADR-0094). It is the job's own fact: a
    # restart or a retry that fell back to the engine's judgement would undo the request.
    reread_thorough: bool = False
    # A retry is a new job: the failed parent stays honest history and every job id names
    # the work that was actually attempted (ADR-0037).
    batch_action: str = ""
    batch_ids: tuple[str, ...] = ()
    batch_labels: tuple[str, ...] = ()
    batch_attrs: dict[str, str] = field(default_factory=dict)
    retry_of: str = ""
    # A turn: the question and the dialogue it belongs to. `None` for an ingest job, which
    # is why every kind check asks this first.
    turn: AskTurn | None = None
    # The journal sequence of the question this turn journalled, once it is written. A
    # restarted process uses it to close a turn whose answer will never arrive, instead of
    # asking the same question again (ADR-0117).
    turn_question_seq: int = 0
    # Set once that closing event is in the journal, so a second restart does not append
    # a second ending to one question.
    turn_closed: bool = False
    state: JobState = JobState.queued
    total: int | None = None
    processed: int = 0
    # The entry being read right now: a file name or a source uri. A page counter cannot be
    # known before the OCR runs, but the file it is working on can.
    current: str = ""
    # What the pipeline is doing with that entry. Empty is a normal value: a job restored
    # from an older journal has no stage, and a finished one has nothing left to do.
    stage: str = ""
    # Durable intent, not a flag on the CancelScope: a cancelled job must stay cancelled
    # after a restart instead of being resumed as an interrupted one.
    cancel_requested: bool = False
    # The same kind of durable intent for single units, by key: the worker that owns the
    # job may be another node, so "take this file back" is recorded first and applied by
    # whoever runs the job (ADR-0092). A key stays here after it was applied.
    skip_requested: list[str] = field(default_factory=list)
    # A name typed after submission, by unit key; it wins over the name the job was
    # submitted with, and an empty one means "the file name after all".
    title_requested: dict[str, str] = field(default_factory=dict)
    error: str | None = None
    error_code: JobErrorCode = JobErrorCode.none
    created_at: datetime = field(default_factory=_now)
    started_at: datetime | None = None
    finished_at: datetime | None = None
    attempts: int = 0
    units: list[JobUnit] = field(default_factory=list)
    documents: list[IngestReport] = field(default_factory=list)

    @property
    def subject(self) -> str:
        return self.principal.subject

    @property
    def domain(self) -> JobDomain:
        """Which of the two surfaces this job belongs to.

        A turn is a job because the answer must outlive the connection that asked for it
        (ADR-0117), and everything a file job promises about its files does not apply to
        it: no units, no `targets`, no retry by file, its own permission to stop.
        """
        return JobDomain.turn if self.turn is not None else JobDomain.ingest

    @property
    def ingest_kind(self) -> IngestKind | None:
        """The queue kind of an ingest, or None for a turn: the DTO cannot say `ask`."""
        if self.turn is not None:
            return None
        return IngestKind(self.kind.value)

    @property
    def kind(self) -> JobKind:
        if self.turn is not None:
            return JobKind.ask
        if self.batch_action:
            return JobKind.batch
        if self.reread_id:
            return JobKind.reread
        if self.upload_id or self.upload_items:
            return JobKind.upload
        if self.sources:
            return JobKind.sources
        if self.paths:
            return JobKind.paths
        return JobKind.corpus

    @property
    def targets(self) -> tuple[str, ...]:
        """The entries the job names, in the vocabulary of its kind.

        Files only: a turn names a question, not a file, and the question is read from
        `turn.query` by the one surface that may show it (ADR-0120 §1).
        """
        if self.turn is not None:
            return ()
        if self.batch_action:
            if self.batch_labels and len(self.batch_labels) == len(self.batch_ids):
                return self.batch_labels
            return self.batch_ids
        if self.reread_id:
            return (self.reread_label or self.reread_id,)
        if self.upload_items:
            return tuple(name or upload_id for upload_id, name, _ in self.upload_items)
        if self.upload_id:
            return (self.upload_name,) if self.upload_name else ()
        if self.sources:
            return self.sources
        if self.paths:
            return self.paths
        return ()

    @property
    def target_labels(self) -> tuple[str, ...]:
        """Display-safe file labels for `targets`, computed once via `ocrrag_core.file_label`."""
        return tuple(label for label in (file_label(item) for item in self.targets) if label)

    @property
    def failures(self) -> tuple[JobUnit, ...]:
        return tuple(unit for unit in self.units if unit.state is UnitState.failed)


def _refresh_progress(job: Job) -> None:
    """Progress is the ledger, not a second counter that can disagree with it.

    A unit that was taken back is not work: it leaves the total instead of counting as done.
    """
    job.total = sum(1 for unit in job.units if unit.state is not UnitState.skipped)
    job.processed = sum(1 for unit in job.units if unit.state in (UnitState.done, UnitState.failed))


def _fail_running(
    job: Job, error: str, *, pending: bool = False, error_code: JobErrorCode | None = None
) -> None:
    """A systemic failure belongs to the unit in flight; giving up also fails pending."""
    states = (UnitState.running, UnitState.pending) if pending else (UnitState.running,)
    for unit in job.units:
        if unit.state in states:
            unit.state = UnitState.failed
            unit.error = unit.error or error
            if not unit.error_code:
                unit.error_code = (
                    error_code if error_code is not None else classify_job_error(unit.error)
                )
    _refresh_progress(job)


def _release_running(job: Job) -> None:
    """A cancelled job read nothing more: the unit in flight is work left, not a failure."""
    for unit in job.units:
        if unit.state is UnitState.running:
            unit.state = UnitState.pending


def _outcome(job: Job) -> JobState:
    """Finish honestly: all done, some done, or nothing done.

    Units that were taken back are not part of the verdict; a job whose every unit was
    taken back was cancelled one file at a time.
    """
    if not job.units:
        return JobState.failed
    kept = [unit for unit in job.units if unit.state is not UnitState.skipped]
    if not kept:
        return JobState.cancelled
    done = sum(1 for unit in kept if unit.state is UnitState.done)
    if done == len(kept):
        return JobState.done
    return JobState.partial if done else JobState.failed
