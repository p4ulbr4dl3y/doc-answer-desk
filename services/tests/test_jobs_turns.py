"""A queued turn: the answer belongs to the dialogue, not to the connection.

The turn is a job, so these tests exercise the two ends of that claim: a question asked
with nobody watching still lands in the journal, and every way a turn can end without an
answer leaves one honest ending there instead of a question that waits forever (ADR-0116).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import anyio
import pytest
from ocrrag_core import (
    Answer,
    AnswerDelta,
    AnswerOptions,
    Hit,
    HitsFound,
    ProgressEvent,
    Registry,
    StepStarted,
    TransientError,
)
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeChunker,
    FakeEmbedder,
    FakeOcr,
    FakeStore,
)
from ocrrag_services import LOCAL_PRINCIPAL, ChatService, PipelineService, Principal
from ocrrag_services.jobs import (
    MAX_ATTEMPTS,
    MAX_JOBS,
    MAX_REPLAY_CHARS,
    TERMINAL_STATES,
    AskTurn,
    Job,
    JobDomain,
    JobKind,
    JobRegistry,
    JobState,
    JobUnit,
    TurnRunning,
    TurnWatch,
    UnitState,
)
from ocrrag_services.jobs.cluster import sweep_once
from ocrrag_services.jobs.store import FileLedger, reset_interrupted
from ocrrag_services.jobs.turns import WATCH_BUFFER
from ocrrag_session_jsonl import AssistantMessage, SessionLog, UserMessage

SPEC = """
version: "2"
corpus: test
corpus_version: v1
stages:
  - {port: ocr, plugin: fake}
  - {port: chunker, plugin: fake}
  - {port: embedder, plugin: fake}
  - {port: store, plugin: fake}
  - {port: answerer, plugin: fake}
"""


class _FailingAnswerer(FakeAnswerer):
    async def answer(self, query: str, hits: Sequence[Hit], opts: AnswerOptions) -> Answer:
        raise TransientError("model is down")


class _BlockingAnswerer(FakeAnswerer):
    """Holds the turn open until the test lets go, like a slow model."""

    def __init__(self) -> None:
        super().__init__()
        self.entered = anyio.Event()
        self.left = anyio.Event()

    async def answer(self, query: str, hits: Sequence[Hit], opts: AnswerOptions) -> Answer:
        self.entered.set()
        try:
            await anyio.sleep_forever()
        finally:
            self.left.set()
        raise AssertionError("unreachable")


class _SteppingAnswerer(FakeAnswerer):
    """Reports a search, then holds the turn open so the journal can be read mid-turn."""

    def __init__(self) -> None:
        super().__init__()
        self.searched = anyio.Event()
        self.release = anyio.Event()

    async def answer(self, query: str, hits: Sequence[Hit], opts: AnswerOptions) -> Answer:
        sink = opts.progress
        assert sink is not None
        sink(StepStarted(step=1, kind="tool_search", query=query))
        sink(HitsFound(step=1, kind="tool_search", query=query))
        self.searched.set()
        await self.release.wait()
        return await super().answer(query, hits, opts)


def _registry(answerer: FakeAnswerer) -> Registry:
    registry = Registry()
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", answerer)
    return registry


class _LeasedFileLedger(FileLedger):
    """The file journal wearing the cluster interface: the sweeper path without a database.

    Only what `sweep_loop` touches is real: `sweep` gives up a running job exactly as
    `PgJobsLedger.sweep` does (same `reset_interrupted`), and `unsettled_turns` comes from
    the journal instead of a process-local working set, because in a cluster no node holds
    the whole queue. `supports_leases` is the one bit a file ledger cannot have of its own.
    """

    supports_leases = True
    node = "test-node"

    async def sweep(self, max_attempts: int) -> int:
        touched = 0
        for job in await self.load():
            if job.state is not JobState.running:
                continue
            reset_interrupted(job, max_attempts)
            await self.save(job, strict=True)
            touched += 1
        return touched


def _spec(tmp_path: Path) -> Path:
    path = tmp_path / "pipeline.yaml"
    path.write_text(SPEC, encoding="utf-8")
    return path


async def _settled(registry: JobRegistry, job_id: str) -> Job:
    with anyio.fail_after(10):
        while True:
            job = await registry.get(job_id)
            if job is not None and job.state in TERMINAL_STATES:
                return job
            await anyio.sleep(0.01)


async def _events(sessions: Path, session_id: str) -> list[object]:
    return await SessionLog(sessions).read(session_id)


async def _journal_until(sessions: Path, session_id: str, kinds: list[str]) -> list[object]:
    """Wait for the journal to hold exactly these records.

    A step is written by a task beside the model, so the answerer's own progress call
    returns before the record is on disk. Bounded, and it reads the same file a follower
    on another node reads - which is the thing under test.
    """
    with anyio.fail_after(10):
        while True:
            events = await _events(sessions, session_id)
            if [event.type for event in events] == kinds:
                return events
            await anyio.sleep(0.01)


async def test_a_question_asked_with_nobody_watching_gets_its_answer(tmp_path: Path) -> None:
    """The point of the queue: the follower is optional, the answer is not."""
    sessions = tmp_path / "sessions"
    async with anyio.create_task_group() as tasks:
        pipeline = await PipelineService.open(_spec(tmp_path), registry=_registry(FakeAnswerer()))
        chat = ChatService.attach(pipeline, sessions)
        registry = await JobRegistry.open(pipeline, tasks, root=tmp_path / "jobs", chat=chat)

        job = await registry.submit_turn(LOCAL_PRINCIPAL, session_id="s1", query="что в акте?")
        assert job.kind is JobKind.ask
        assert (tmp_path / "jobs" / f"{job.id}.json").exists(), "durable before the 202"

        settled = await _settled(registry, job.id)
        tasks.cancel_scope.cancel()

    assert settled.state is JobState.done
    assert settled.units[0].state is UnitState.done
    assert settled.turn_question_seq == 1
    assert settled.turn_closed is True
    events = await _events(sessions, "s1")
    assert isinstance(events[1], UserMessage)
    assert isinstance(events[-1], AssistantMessage)
    assert events[-1].text
    assert events[-1].attrs["ocrrag.question_seq"] == "1"


async def test_a_failed_turn_says_so_in_the_dialogue(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    async with anyio.create_task_group() as tasks:
        pipeline = await PipelineService.open(
            _spec(tmp_path), registry=_registry(_FailingAnswerer())
        )
        chat = ChatService.attach(pipeline, sessions)
        registry = await JobRegistry.open(pipeline, tasks, root=tmp_path / "jobs", chat=chat)

        job = await registry.submit_turn(LOCAL_PRINCIPAL, session_id="s1", query="что в акте?")
        settled = await _settled(registry, job.id)
        tasks.cancel_scope.cancel()

    assert settled.state is JobState.failed
    assert settled.error == "TransientError: model is down"
    # Not claimed here: the registry only asserts "closed" where it saw the ending written,
    # and a turn that fails while writing that ending must be left for the orphan pass.
    assert settled.turn_closed is False
    events = await _events(sessions, "s1")
    assert sum(isinstance(event, UserMessage) for event in events) == 1
    assert isinstance(events[-1], AssistantMessage)
    assert events[-1].attrs["error"] == "TransientError"


async def test_a_cancelled_turn_is_closed_and_the_question_stays_once(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    answerer = _BlockingAnswerer()
    async with anyio.create_task_group() as tasks:
        pipeline = await PipelineService.open(_spec(tmp_path), registry=_registry(answerer))
        chat = ChatService.attach(pipeline, sessions)
        registry = await JobRegistry.open(pipeline, tasks, root=tmp_path / "jobs", chat=chat)

        job = await registry.submit_turn(LOCAL_PRINCIPAL, session_id="s1", query="что в акте?")
        await answerer.entered.wait()
        await registry.cancel_turn(LOCAL_PRINCIPAL, "s1")
        await answerer.left.wait()
        settled = await _settled(registry, job.id)
        tasks.cancel_scope.cancel()

    assert settled.state is JobState.cancelled
    assert settled.turn_closed is False
    # Nobody is left listening to a turn that is over: a watch kept here would leak a
    # buffer per turn, and a follower that joined it would wait for frames forever.
    assert registry.watch(job.id) is None
    events = await _events(sessions, "s1")
    assert sum(isinstance(event, UserMessage) for event in events) == 1
    assert isinstance(events[-1], AssistantMessage)
    assert events[-1].attrs["error"] == "Cancelled"


async def test_a_turn_belongs_to_whoever_asked_it(tmp_path: Path) -> None:
    """Stopping is the asker's call: another token cannot stop, or even name, the turn."""
    sessions = tmp_path / "sessions"
    answerer = _BlockingAnswerer()
    alice = Principal(subject="alice", kind="token", scopes=frozenset({"ask"}))
    bob = Principal(subject="bob", kind="token", scopes=frozenset({"ask"}))
    async with anyio.create_task_group() as tasks:
        pipeline = await PipelineService.open(_spec(tmp_path), registry=_registry(answerer))
        chat = ChatService.attach(pipeline, sessions)
        registry = await JobRegistry.open(pipeline, tasks, root=tmp_path / "jobs", chat=chat)

        job = await registry.submit_turn(alice, session_id="s1", query="что в акте?")
        await answerer.entered.wait()
        # No 403 and no disclosure: to a stranger the dialogue simply has no turn.
        assert await registry.turn_for_session(bob, "s1") is None
        assert await registry.cancel_turn(bob, "s1") is None
        running = await registry.get(job.id)
        assert running is not None
        assert running.state is not JobState.cancelled
        assert await registry.turn_for_session(alice, "s1") is not None
        await registry.cancel_turn(LOCAL_PRINCIPAL, "s1")
        await answerer.left.wait()
        await _settled(registry, job.id)
        tasks.cancel_scope.cancel()

    events = await _events(sessions, "s1")
    assert isinstance(events[-1], AssistantMessage)
    assert events[-1].attrs["error"] == "Cancelled"


async def test_a_dialogue_asks_one_question_at_a_time(tmp_path: Path) -> None:
    """Two answers to one question, or an answer before its question, read as noise."""
    sessions = tmp_path / "sessions"
    answerer = _BlockingAnswerer()
    async with anyio.create_task_group() as tasks:
        pipeline = await PipelineService.open(_spec(tmp_path), registry=_registry(answerer))
        chat = ChatService.attach(pipeline, sessions)
        registry = await JobRegistry.open(pipeline, tasks, root=tmp_path / "jobs", chat=chat)

        job = await registry.submit_turn(LOCAL_PRINCIPAL, session_id="s1", query="первый")
        await answerer.entered.wait()
        with pytest.raises(TurnRunning):
            await registry.submit_turn(LOCAL_PRINCIPAL, session_id="s1", query="второй")
        await registry.cancel_turn(LOCAL_PRINCIPAL, "s1")
        await answerer.left.wait()
        await _settled(registry, job.id)
        tasks.cancel_scope.cancel()

    events = await _events(sessions, "s1")
    assert [event.text for event in events if isinstance(event, UserMessage)] == ["первый"]


async def test_a_buffered_answer_holds_the_dialogue_like_a_queued_one(tmp_path: Path) -> None:
    """`POST /ask` answers inside its request, so it leaves no row to refuse a second turn.

    The dialogue is still one question at a time: while the buffered answer runs, a queued
    turn for the same dialogue is refused, and the refusal ends with the answer — or the
    next question would wait forever on a turn nobody can see.
    """
    async with anyio.create_task_group() as tasks:
        pipeline = await PipelineService.open(_spec(tmp_path), registry=_registry(FakeAnswerer()))
        chat = ChatService.attach(pipeline, tmp_path / "sessions")
        registry = await JobRegistry.open(pipeline, tasks, root=tmp_path / "jobs", chat=chat)

        async with registry.inline_turn(LOCAL_PRINCIPAL, "s1"):
            with pytest.raises(TurnRunning):
                await registry.submit_turn(LOCAL_PRINCIPAL, session_id="s1", query="второй")
            with pytest.raises(TurnRunning):
                async with registry.inline_turn(LOCAL_PRINCIPAL, "s1"):
                    pass
        # Released: the dialogue is free again, and another dialogue never was blocked.
        async with registry.inline_turn(LOCAL_PRINCIPAL, "s2"):
            await registry.submit_turn(LOCAL_PRINCIPAL, session_id="s1", query="третий")
        tasks.cancel_scope.cancel()


async def test_an_interrupted_turn_is_closed_and_never_asked_again(tmp_path: Path) -> None:
    """A process that dies owes the journal an ending, not a second question."""
    sessions = tmp_path / "sessions"
    jobs = tmp_path / "jobs"
    async with anyio.create_task_group() as tasks:
        pipeline = await PipelineService.open(_spec(tmp_path), registry=_registry(FakeAnswerer()))
        chat = ChatService.attach(pipeline, sessions)
        # What a hard crash leaves behind: the question in the dialogue, the turn in the
        # ledger still `running`, and no answer coming.
        log = SessionLog(sessions)
        await log.start("s1", namespace=chat.namespace, pipeline_hash=chat.pipeline_hash)
        await log.append("s1", UserMessage(text="что в акте?"))
        job = Job(
            id="cafe01",
            principal=LOCAL_PRINCIPAL,
            turn=AskTurn(session_id="s1", query="что в акте?"),
            turn_question_seq=1,
            state=JobState.running,
            units=[JobUnit(key="s1", label="что в акте?", state=UnitState.running)],
        )
        await FileLedger(jobs).save(job, strict=True)

        registry = await JobRegistry.open(pipeline, tasks, root=jobs, chat=chat)
        restored = await registry.get(job.id)
        tasks.cancel_scope.cancel()

    assert restored is not None
    assert restored.state is JobState.failed
    assert restored.turn_question_seq == 1
    assert restored.turn_closed is True
    events = await _events(sessions, "s1")
    assert sum(isinstance(event, UserMessage) for event in events) == 1, "asked twice"
    assert isinstance(events[-1], AssistantMessage)
    assert events[-1].attrs["error"] == "Interrupted"


async def test_the_sweep_closes_the_journal_turn_it_gave_up(tmp_path: Path) -> None:
    """The cluster sweeper is the one that knows the answer died: it owes the ending.

    `reset_interrupted` gives a turn up instead of replaying it, so a question with no
    ending stays in the dialogue until some process closes it. The sweeper itself may run
    on a replica without a `ChatService`, so the closing pass runs on every sweep window
    and it is the ledger, not the newest rows, that names the turns to close.
    """
    sessions = tmp_path / "sessions"
    async with anyio.create_task_group() as tasks:
        pipeline = await PipelineService.open(_spec(tmp_path), registry=_registry(FakeAnswerer()))
        chat = ChatService.attach(pipeline, sessions)
        ledger = _LeasedFileLedger(tmp_path / "jobs")
        registry = await JobRegistry.open(pipeline, tasks, ledger=ledger, chat=chat, consume=False)
        # What a worker that died holding the lease leaves behind: the question is in the
        # journal, the turn is still `running` in the ledger, and no answer is coming.
        log = SessionLog(sessions)
        await log.start("s1", namespace=chat.namespace, pipeline_hash=chat.pipeline_hash)
        await log.append("s1", UserMessage(text="что в акте?"))
        job = Job(
            id="cafe02",
            principal=LOCAL_PRINCIPAL,
            turn=AskTurn(session_id="s1", query="что в акте?"),
            turn_question_seq=1,
            state=JobState.running,
            attempts=1,
            units=[JobUnit(key="s1", label="что в акте?", state=UnitState.running)],
        )
        await ledger.save(job, strict=True)

        reclaimed = await sweep_once(registry, MAX_ATTEMPTS)
        gathered = await registry.get(job.id)
        tasks.cancel_scope.cancel()

    assert reclaimed == 1
    assert gathered is not None
    assert gathered.state is JobState.failed
    assert gathered.turn_closed is True, "the sweep marked the turn closed without closing it"
    events = await _events(sessions, "s1")
    assert sum(isinstance(event, UserMessage) for event in events) == 1, "asked twice"
    assert isinstance(events[-1], AssistantMessage)
    assert events[-1].attrs["error"] == "Interrupted"


async def test_a_turn_owed_an_ending_is_found_below_the_history_cap(tmp_path: Path) -> None:
    """The orphan is the old row: a newest-`MAX_JOBS` window would lose it forever.

    A question asked a hundred ingests ago is exactly the one still waiting for its
    ending, so the closing pass asks the ledger for the turns it owes, not for the
    history it would like to show.
    """
    sessions = tmp_path / "sessions"
    async with anyio.create_task_group() as tasks:
        pipeline = await PipelineService.open(_spec(tmp_path), registry=_registry(FakeAnswerer()))
        chat = ChatService.attach(pipeline, sessions)
        ledger = _LeasedFileLedger(tmp_path / "jobs")
        registry = await JobRegistry.open(pipeline, tasks, ledger=ledger, chat=chat, consume=False)
        log = SessionLog(sessions)
        await log.start("s1", namespace=chat.namespace, pipeline_hash=chat.pipeline_hash)
        await log.append("s1", UserMessage(text="что в акте?"))
        orphan = Job(
            id="cafe03",
            principal=LOCAL_PRINCIPAL,
            turn=AskTurn(session_id="s1", query="что в акте?"),
            turn_question_seq=1,
            state=JobState.failed,
            created_at=datetime(2020, 1, 1, tzinfo=UTC),
            units=[JobUnit(key="s1", label="что в акте?", state=UnitState.failed)],
        )
        await ledger.save(orphan, strict=True)
        for index in range(MAX_JOBS + 5):
            newer = Job(
                id=f"beef{index:04d}",
                principal=LOCAL_PRINCIPAL,
                state=JobState.done,
                created_at=datetime(2026, 1, 1, tzinfo=UTC),
                units=[JobUnit(key=f"f{index}", label=f"f{index}.pdf", state=UnitState.done)],
            )
            await ledger.save(newer, strict=True)

        await sweep_once(registry, MAX_ATTEMPTS)
        gathered = await registry.get(orphan.id)
        tasks.cancel_scope.cancel()

    assert gathered is not None
    assert gathered.turn_closed is True
    events = await _events(sessions, "s1")
    assert isinstance(events[-1], AssistantMessage)
    assert events[-1].attrs["error"] == "Interrupted"


async def test_a_restore_closes_an_old_orphan_in_a_deep_file_ledger(tmp_path: Path) -> None:
    """File mode has no history window to lose it in, and must keep it that way."""
    sessions = tmp_path / "sessions"
    jobs = tmp_path / "jobs"
    pipeline = await PipelineService.open(_spec(tmp_path), registry=_registry(FakeAnswerer()))
    chat = ChatService.attach(pipeline, sessions)
    log = SessionLog(sessions)
    await log.start("s1", namespace=chat.namespace, pipeline_hash=chat.pipeline_hash)
    await log.append("s1", UserMessage(text="что в акте?"))
    ledger = FileLedger(jobs)
    orphan = Job(
        id="cafe04",
        principal=LOCAL_PRINCIPAL,
        turn=AskTurn(session_id="s1", query="что в акте?"),
        turn_question_seq=1,
        state=JobState.failed,
        created_at=datetime(2020, 1, 1, tzinfo=UTC),
        units=[JobUnit(key="s1", label="что в акте?", state=UnitState.failed)],
    )
    await ledger.save(orphan, strict=True)
    # The newer history belongs to another caller: `_prune` keeps the newest `MAX_JOBS` per
    # subject, and this test is about the orphan surviving a deep ledger, not about pruning.
    bulk = Principal(subject="bulk", scopes=frozenset({"*"}), kind="token")
    for index in range(MAX_JOBS + 5):
        await ledger.save(
            Job(
                id=f"feed{index:04d}",
                principal=bulk,
                state=JobState.done,
                created_at=datetime(2026, 1, 1, tzinfo=UTC),
                units=[JobUnit(key=f"f{index}", label=f"f{index}.pdf", state=UnitState.done)],
            ),
            strict=True,
        )

    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(pipeline, tasks, root=jobs, chat=chat)
        gathered = await registry.get(orphan.id)
        tasks.cancel_scope.cancel()

    assert gathered is not None
    assert gathered.turn_closed is True
    events = await _events(sessions, "s1")
    assert isinstance(events[-1], AssistantMessage)
    assert events[-1].attrs["error"] == "Interrupted"


async def test_a_follower_sees_the_turn_and_its_stream_ends(tmp_path: Path) -> None:
    """Watching is an attachment to the work, not the owner of it."""
    sessions = tmp_path / "sessions"
    async with anyio.create_task_group() as tasks:
        pipeline = await PipelineService.open(_spec(tmp_path), registry=_registry(FakeAnswerer()))
        chat = ChatService.attach(pipeline, sessions)
        registry = await JobRegistry.open(pipeline, tasks, root=tmp_path / "jobs", chat=chat)

        job = await registry.submit_turn(LOCAL_PRINCIPAL, session_id="s1", query="что в акте?")
        watch = registry.watch(job.id)
        assert watch is not None
        seen: list[ProgressEvent] = []
        with anyio.fail_after(10):
            async for event in watch.subscribe():
                seen.append(event)
        await _settled(registry, job.id)
        tasks.cancel_scope.cancel()

    assert seen, "a follower of a running turn hears nothing"


def test_a_follower_that_arrives_late_is_told_what_it_missed() -> None:
    """A reload joins a turn mid-answer: the stages and the text so far are the report.

    Without the replay a reloaded screen starts from «Ищу в документах» while the model is
    already writing, and the clock restarts at zero — the reader is told the turn began
    when they opened the tab.
    """
    watch = TurnWatch()
    watch.publish(StepStarted(step=1, kind="retrieve", query="акт"))
    watch.publish(HitsFound(step=1, kind="retrieve", query="акт"))
    watch.publish(AnswerDelta(text="В акте "))
    watch.publish(AnswerDelta(text="сказано"))

    steps, text, live = watch.join()
    assert [type(event) for event in steps] == [StepStarted, HitsFound]
    assert text == "В акте сказано"
    watch.publish(AnswerDelta(text=" это."))
    assert live.receive_nowait() == AnswerDelta(text=" это.")


def test_a_follower_that_cannot_keep_up_learns_that_its_stream_ended() -> None:
    """A dropped follower is closed, not abandoned: the answer is waiting in the journal.

    Discarding the sender and leaving the receiver open is a follower whose `async for`
    never ends — the response hangs with the answer already on disk.
    """
    watch = TurnWatch()
    _, _, live = watch.join()
    for _ in range(WATCH_BUFFER + 1):
        watch.publish(AnswerDelta(text="."))

    async def drain() -> list[ProgressEvent]:
        return [event async for event in live]

    seen = anyio.run(drain)
    assert watch.finished is False, "the turn is still running; only this follower is gone"
    assert len(seen) == WATCH_BUFFER


def test_a_late_follower_joins_the_text_where_the_live_edge_begins() -> None:
    """The preview keeps the newest text, so the replay meets the live edge without a seam.

    Cutting the other way round - keep the first 4000 characters, drop the rest - leaves a
    reloaded screen with the start of the answer, then the current tail, and a hole in the
    middle: two passages that were never next to each other, and a jump when the answer
    frame replaces them. The preview has to end where the model will continue.
    """
    watch = TurnWatch()
    written = ""
    for index in range(MAX_REPLAY_CHARS // 10 + 10):
        chunk = f"{index:09d} "
        watch.publish(AnswerDelta(text=chunk))
        written += chunk

    _, preview, live = watch.join()
    assert len(preview) == MAX_REPLAY_CHARS
    assert preview == written[-MAX_REPLAY_CHARS:], "the preview is the newest text"

    tail = ("конец ", "ответа")
    received: list[ProgressEvent] = []
    for chunk in tail:
        watch.publish(AnswerDelta(text=chunk))
        received.append(live.receive_nowait())
    rest = "".join(event.text for event in received if isinstance(event, AnswerDelta))

    # The seam: what a late follower replays, then what it receives live, is one stretch of
    # the model's text - nothing missing between them and nothing sent twice.
    whole = written + "".join(tail)
    assert whole.endswith(preview + rest)
    assert len(preview + rest) == MAX_REPLAY_CHARS + len(rest)


async def test_a_running_turn_leaves_its_steps_in_the_journal(tmp_path: Path) -> None:
    """A step is durable while the turn still runs: it is the edge another node reads.

    A follower that attaches elsewhere has no watch to join. If the steps were only written
    once the answer arrived, its screen would show «Ищу в документах» and nothing else for
    the whole turn - the one thing it can say that is definitely not what is happening.
    """
    sessions = tmp_path / "sessions"
    answerer = _SteppingAnswerer()
    async with anyio.create_task_group() as tasks:
        pipeline = await PipelineService.open(_spec(tmp_path), registry=_registry(answerer))
        chat = ChatService.attach(pipeline, sessions)
        tasks.start_soon(chat.ask, LOCAL_PRINCIPAL, "s1", "что в акте?")
        await answerer.searched.wait()
        # The model has not answered yet, and the step it took is already in the journal.
        mid = await _journal_until(sessions, "s1", ["session", "user", "tool_call", "tool_result"])
        answerer.release.set()

    assert all(event.type != "assistant" for event in mid), "the answer is not written yet"
    events = await _events(sessions, "s1")
    assert [event.type for event in events] == [
        "session",
        "user",
        "tool_call",
        "tool_result",
        "assistant",
    ], "a step is written once, and before the answer it explains"


class _GatedPruneLedger(FileLedger):
    """Admits, then refuses the housekeeping that follows the admission."""

    def __init__(self, root: Path, failure: Exception) -> None:
        super().__init__(root)
        self.failure = failure
        self.broken = False
        self.admitted: list[str] = []

    async def admit(self, job: Job, limit: int, local_pending: int) -> None:
        await super().admit(job, limit, local_pending)
        self.admitted.append(job.id)

    async def forget_overflow(
        self, max_jobs: int, *, domain: JobDomain | None = None, subject: str | None = None
    ) -> list[str]:
        if self.broken:
            raise self.failure
        return await super().forget_overflow(max_jobs, domain=domain, subject=subject)


@pytest.mark.parametrize(
    "failure",
    [TransientError("the ledger cannot be pruned"), OSError("the journal disk is gone")],
    ids=["transient", "oserror"],
)
async def test_a_turn_that_cannot_be_pruned_after_is_not_left_in_the_queue(
    tmp_path: Path, failure: Exception
) -> None:
    """A 500 means the question was not taken: it must not sit in the queue unanswered.

    The row is written before the housekeeping runs, so a failure there used to leave a
    turn nobody heard of — a dialogue that looks busy forever, in a journal with no
    question in it. The refusal has to be total or not happen at all.
    """
    sessions = tmp_path / "sessions"
    ledger = _GatedPruneLedger(tmp_path / "jobs", failure)
    async with anyio.create_task_group() as tasks:
        pipeline = await PipelineService.open(_spec(tmp_path), registry=_registry(FakeAnswerer()))
        chat = ChatService.attach(pipeline, sessions)
        registry = await JobRegistry.open(
            pipeline, tasks, root=tmp_path / "jobs", ledger=ledger, chat=chat
        )
        ledger.broken = True
        with pytest.raises(type(failure)):
            await registry.submit_turn(LOCAL_PRINCIPAL, session_id="s1", query="что в акте?")
        assert ledger.admitted, "the turn never reached the ledger: there is nothing to undo"
        assert await ledger.load_one(ledger.admitted[0]) is None, "the refused turn was kept"
        assert await ledger.load() == [], "the refused turn is still queued somewhere"
        assert await registry.get(ledger.admitted[0]) is None
        assert await registry.turn_for_session(LOCAL_PRINCIPAL, "s1") is None
        tasks.cancel_scope.cancel()

    assert not sessions.exists() or not any(sessions.iterdir()), (
        "a submission the caller was told failed wrote a question into the dialogue"
    )
