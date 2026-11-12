"""Turning use-case data into terminal lines: no I/O, no policy of its own.

Every window shown here was already computed by the server (ADR-0045, ADR-0048): the CLI
prints `SearchHit.snippet` and `Citation.snippet` instead of re-cutting the text, so the
terminal and the browser quote the same passage. Names come from `source`/`title`, not the
document id, because a person reads files, not hashes; the id stays in the line for a
copy-paste into the next command.
"""

from __future__ import annotations

from collections.abc import Sequence

from ocrrag_core import Answer, Citation
from ocrrag_services import (
    DocumentInfo,
    DocumentPages,
    SearchHit,
    SessionDetail,
    SessionInfo,
    SourceChange,
)

INDENT = "    "


def pages(page_from: int, page_to: int) -> str:
    """1-based human pagination; the IR keeps zero-based page indexes."""
    if page_to == page_from:
        return f"p.{page_from + 1}"
    return f"p.{page_from + 1}-{page_to + 1}"


def document_name(*candidates: str) -> str:
    """First meaningful name among the candidates this adapter was given.

    The rule itself is `ocrrag_core.titles.document_display_name`, and the server answers it
    as `display_name`; this helper is the last resort of a row that has no DTO of its own.
    """
    for value in candidates:
        name = value.strip()
        if name:
            return name
    return "?"


def document_row(document: DocumentInfo, *, verbose: bool = False) -> str:
    # The server decided the name; the chain runs only for a payload that predates the
    # field. It cannot tell a typed title from an OCR one, so it names by the file first,
    # as the rule does for a document nobody named (ADR-0091).
    name = document_name(
        document.display_name,
        document.source_name,
        document.source,
        document.heading,
        document.title,
        document.document_id,
    )
    span = pages(document.page_from, document.page_to)
    line = f"{document.document_id}  {span:<10} chunks={document.chunks:<4} {name}"
    if verbose:
        facets = " ".join(f"{key}={value}" for key, value in sorted(document.attrs.items()))
        extra = f"{document.origin or 'unknown'} {facets}".strip()
        line = f"{line}  [{extra}]" if extra else line
    return line


def document_detail(view: DocumentPages) -> list[str]:
    name = document_name(view.title, view.source_name, view.source, view.document_id)
    lines = [
        f"document: {view.document_id}",
        f"name: {name}",
        f"origin: {view.origin or 'unknown'}",
        f"pages: {view.page_count}",
        f"source: {view.source or '-'}",
        f"content: {view.content_hash or '-'}",
        f"namespace: {view.namespace}",
    ]
    return lines


def hit_lines(number: int, hit: SearchHit) -> list[str]:
    name = document_name(hit.source, hit.document_id)
    head = (
        f"[{number}] {name} {pages(hit.page_from, hit.page_to)} "
        f"({hit.chunk_id}) score={hit.score:.4f} kind={hit.score_kind}"
    )
    return [head, f"{INDENT}{hit.snippet}"] if hit.snippet else [head]


def citation_lines(number: int, citation: Citation) -> list[str]:
    name = document_name(citation.source, citation.document_id)
    return [
        f"[{number}] {name} {pages(citation.page_from, citation.page_to)} ({citation.chunk_id})",
        f"{INDENT}{citation.snippet}",
    ]


def answer_lines(answer: Answer) -> list[str]:
    """The answer and its evidence; verdicts are a separate, deliberately loud line."""
    lines = [answer.text]
    if answer.citations:
        lines.append("")
        lines.append("citations:")
        for number, citation in enumerate(answer.citations, 1):
            lines.extend(citation_lines(number, citation))
    return lines


def verdict_lines(answer: Answer) -> list[str]:
    """What the answerer said about its own answer, in words a reader acts on."""
    lines: list[str] = []
    if answer.refused:
        lines.append("refused: the corpus holds no answer to this question")
    if answer.truncated:
        lines.append("truncated: the model hit its output limit, the answer is incomplete")
    if answer.escalation is not None:
        outcome = "answered" if answer.escalation.produced else answer.escalation.outcome
        lines.append(
            f"escalated to {answer.escalation.answerer or 'a deeper answerer'} ({outcome})"
        )
    if answer.grounding == "auto":
        lines.append("grounding: citations were attached by the pipeline, not the answerer")
    return lines


def footer_lines(
    *,
    pipeline_hash: str,
    k: int | None,
    seconds: float,
    citations: int,
    steps: int,
) -> list[str]:
    parts = [f"pipeline {pipeline_hash[:8]}"]
    if k is not None:
        parts.append(f"k={k}")
    parts.append(f"{seconds:.1f}s")
    parts.append(counted(citations, "citation"))
    if steps:
        parts.append(counted(steps, "step"))
    return [" · ".join(parts)]


def citation_name(citation: Citation) -> str:
    """The name a citation prints, in the order the server itself resolves it.

    The server names the document (`document_title`) because a dialogue used to ask the
    corpus once per source for a value it had; the source uri is what a citation from a
    build that predates the field has. Both are printed instead of the id, because an id
    tells a reader nothing about which document was quoted.
    """
    return document_name(citation.document_title, citation.source, citation.document_id)


def hit_summary(number: int, citation: Citation) -> str:
    """One narrating line for a fragment the answerer found mid-turn."""
    name = citation_name(citation)
    span = pages(citation.page_from, citation.page_to)
    return f"  [{number}] {name} {span} ({citation.chunk_id})"


def session_row(entry: SessionInfo) -> str:
    return f"{entry.started_at}  {entry.session_id}  {entry.title or '-'}  ({entry.namespace})"


def session_detail(detail: SessionDetail, *, verbose: bool = False) -> list[str]:
    """A dialogue as a transcript: questions, answers, evidence, then the steps."""
    header = session_row(detail.session)
    lines = [header, ""]
    for message in detail.messages:
        marker = "you>" if message.role == "user" else "rag>"
        lines.append(f"{marker} {message.text}")
        for number, citation in enumerate(message.citations, 1):
            name = citation_name(citation)
            lines.append(
                f"{INDENT}[{number}] {name} "
                f"{pages(citation.page_from, citation.page_to)} ({citation.chunk_id})"
            )
            if verbose:
                lines.append(f"{INDENT}{INDENT}{citation.snippet}")
        if verbose:
            for step in message.steps:
                lines.append(
                    f"{INDENT}step {step.step} {step.kind} «{step.query}» → {step.hits} hits"
                )
        lines.append("")
    return lines


def scan_lines(changes: Sequence[SourceChange]) -> list[str]:
    return [f"{change.state:<10} {change.uri} {change.document_id}".rstrip() for change in changes]


def counted(count: int, word: str, *, plural_word: str | None = None) -> str:
    """`1 document`, `3 documents`: the CLI speaks one language, so one rule."""
    if count == 1:
        return f"1 {word}"
    return f"{count} {plural_word or word + 's'}"


__all__ = [
    "INDENT",
    "answer_lines",
    "citation_lines",
    "counted",
    "document_detail",
    "document_name",
    "document_row",
    "footer_lines",
    "hit_lines",
    "hit_summary",
    "pages",
    "scan_lines",
    "session_detail",
    "session_row",
    "verdict_lines",
]
