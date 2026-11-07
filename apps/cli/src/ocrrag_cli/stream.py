"""A live turn: the answer streams to stdout, the steps narrate on stderr.

The events are the pipeline's own `ProgressEvent`s - the same four the HTTP stream speaks
(`step`, `hits`, `delta`, `answer`), so a terminal and a browser describe a turn with one
vocabulary. `--jsonl` prints them as lines; a person gets the text as it is written.
"""

from __future__ import annotations

from ocrrag_core import AnswerCompleted, AnswerDelta, HitsFound, ProgressEvent, StepStarted

from .console import Console
from .render import hit_summary


class TurnPrinter:
    """Turns progress events into terminal output, and remembers what it showed."""

    def __init__(
        self,
        console: Console,
        *,
        show_steps: bool = False,
        show_hits: bool = False,
        stream_text: bool = True,
    ) -> None:
        self.console = console
        self.show_steps = show_steps
        self.show_hits = show_hits
        self.stream_text = stream_text
        self.streamed = False
        self.steps = 0
        self.fragments = 0

    def sink(self, event: ProgressEvent) -> None:
        if isinstance(event, StepStarted):
            self.steps = max(self.steps, event.step)
            self._step(event)
        elif isinstance(event, HitsFound):
            self.steps = max(self.steps, event.step)
            self.fragments += len(event.hits)
            self._hits(event)
        elif isinstance(event, AnswerDelta):
            self._delta(event)
        elif isinstance(event, AnswerCompleted):
            self.console.clear_status()

    def finish(self) -> None:
        """Close the line the stream left open; nothing to do for a piped JSON stream."""
        self.console.clear_status()
        if self.streamed and not self.console.machine:
            self.console.line()

    def _step(self, event: StepStarted) -> None:
        if self.console.jsonl:
            self.console.event(
                "step", {"step": event.step, "kind": event.kind, "query": event.query}
            )
            return
        if not self.show_steps:
            return
        query = f" «{event.query}»" if event.query else ""
        self.console.note(f"step {event.step} {event.kind}{query}")

    def _hits(self, event: HitsFound) -> None:
        if self.console.jsonl:
            self.console.event(
                "hits",
                {
                    "step": event.step,
                    "kind": event.kind,
                    "query": event.query,
                    "duration_ms": event.duration_ms,
                    "hits": [fragment.model_dump(mode="json") for fragment in event.hits],
                },
            )
            return
        if not self.show_hits:
            return
        self.console.note(f"step {event.step} {event.kind} → {len(event.hits)} fragments")
        for number, fragment in enumerate(event.hits, 1):
            self.console.note(hit_summary(number, fragment))

    def _delta(self, event: AnswerDelta) -> None:
        if self.console.jsonl:
            self.console.event("delta", {"text": event.text})
            return
        if not self.stream_text:
            # `--no-stream`: the deltas still arrive, the answer is printed whole at the end.
            return
        self.streamed = True
        self.console.write(event.text)


__all__ = ["TurnPrinter"]
