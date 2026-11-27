"""Dataset rows: what a question is, how it is stored, and how spans become questions.

A dataset is JSONL, one question per line. `relevant_chunk_ids` are ids from the store,
so a dataset is always tied to one ingest; `queries_fingerprint` covers only the question
texts, and that is what invalidates a baseline: a re-ingest may rename chunks, but the
measuring stick must not move.

A golden row carries `evidence` - verbatim quotes from the corpus - instead of chunk ids:
`resolve_evidence` maps them to chunks after ingest, so the same labels survive a different
`max_tokens`, tokenizer or chunker. The span builder is the label-free opposite: it takes a
structural slice of an OCR block and marks every chunk that contains it. That measures
retrievability of content that belongs together, not answer quality.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from ocrrag_core import Chunk, ConfigError, Document, EscalationInfo, Spec
from pydantic import ValidationError, model_validator

# A span is a prefix of a block, not a sentence: no sentence-boundary guesses, and a span
# is guaranteed to appear verbatim in the rendered chunk text.
SPAN_MIN_CHARS = 80
SPAN_MAX_CHARS = 240
SPAN_BLOCK_TYPES = frozenset({"text", "title", "list", "footnote", "caption", "other"})

# Shortest acceptable evidence quote: below this a substring match labels chunks by accident.
EVIDENCE_MIN_CHARS = 20


class Evidence(Spec):
    """A verbatim quote from one page. `page` is provenance for review, not a match key.

    Matching is document-wide and whitespace-insensitive, so a quote that spans two chunks
    (an overlap, a block boundary) labels both instead of failing the whole run.
    """

    document_id: str
    page: int | None = None
    quote: str

    @model_validator(mode="after")
    def _check_evidence(self) -> Evidence:
        if not self.document_id.strip():
            raise ValueError("evidence document_id must not be empty")
        if len(" ".join(self.quote.split())) < EVIDENCE_MIN_CHARS:
            raise ValueError(f"evidence quote is shorter than {EVIDENCE_MIN_CHARS} characters")
        return self


class Question(Spec):
    """One row of the dataset. `must_refuse` questions carry no relevance by definition."""

    id: str
    query: str
    relevant_chunk_ids: tuple[str, ...] = ()
    relevant_doc_ids: tuple[str, ...] = ()
    evidence: tuple[Evidence, ...] = ()
    reference_answer: str | None = None
    must_refuse: bool = False
    # "fact", "numeric", "table", "multi_hop", "short", "refusal" in the golden set; free text
    # here on purpose: the schema validates labels, not a taxonomy that will keep growing.
    type: str = ""
    # "dev" or "heldout" in a partitioned set; empty when the rows are not split. The split is
    # question-level and page-disjoint, so a held-out score is not inflated by its neighbours.
    split: Literal["", "dev", "heldout"] = ""

    @model_validator(mode="after")
    def _check_row(self) -> Question:
        if not self.id.strip():
            raise ValueError("id must not be empty")
        if not self.query.strip():
            raise ValueError("query must not be empty")
        labelled = bool(self.relevant_chunk_ids or self.relevant_doc_ids or self.evidence)
        if self.must_refuse and labelled:
            raise ValueError("a must_refuse question cannot carry relevant ids or evidence")
        if not self.must_refuse and not labelled:
            raise ValueError("a question needs evidence, relevant_chunk_ids or relevant_doc_ids")
        return self


class Dataset(Spec):
    name: str
    questions: tuple[Question, ...]

    @model_validator(mode="after")
    def _check_unique(self) -> Dataset:
        if not self.questions:
            raise ValueError("dataset has no questions")
        seen: set[str] = set()
        for question in self.questions:
            if question.id in seen:
                raise ValueError(f"duplicate question id {question.id!r}")
            seen.add(question.id)
        return self


class AnswerRecord(Spec):
    """What the answerer returned, reduced to what answer metrics need.

    `refused` is tri-state on purpose: `True`/`False` come from an explicit signal (an
    `Answer.attrs` flag), never from reading the text. `None` means "not recorded", and a
    refusal metric does not guess it: such a row drops out of `refusal_correct`.
    """

    text: str
    citations: tuple[str, ...] = ()
    refused: bool | None = None
    escalation: EscalationInfo | None = None

    @model_validator(mode="after")
    def _check_citations(self) -> AnswerRecord:
        blank = [citation for citation in self.citations if not citation.strip()]
        if blank:
            raise ValueError("answer citations must not be empty")
        return self


class Prediction(Spec):
    """What a pipeline returned for one question, reduced to what metrics need.

    `answer` is optional so retrieval-only runs stay valid and unchanged: their predictions
    serialise exactly as before, and answer metrics have no row for them.
    """

    id: str
    chunk_ids: tuple[str, ...]
    document_ids: tuple[str, ...] = ()
    answer: AnswerRecord | None = None


def queries_fingerprint(dataset: Dataset) -> str:
    """Hash of the question texts only: labels may follow a re-chunking, queries may not."""
    payload = [[question.id, question.query] for question in dataset.questions]
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def select_split(dataset: Dataset, split: str) -> Dataset:
    """Keep one side of the split; the dataset name carries it into the snapshot.

    A missing side is a `ConfigError`, not an empty run: a zero-question score looks like a
    result and hides a typo in `--split`.
    """
    if not split:
        return dataset
    questions = tuple(question for question in dataset.questions if question.split == split)
    if not questions:
        raise ConfigError(f"{dataset.name}: no question carries split={split!r}")
    return dataset.model_copy(update={"name": f"{dataset.name}:{split}", "questions": questions})


def load_dataset(path: str | Path) -> Dataset:
    """Read JSONL rows; a malformed line names its line number and stops the run."""
    file = Path(path)
    questions: list[Question] = []
    for number, line in enumerate(file.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ConfigError(f"{file.name}:{number}: not JSON ({exc.msg})") from exc
        if not isinstance(raw, dict):
            raise ConfigError(f"{file.name}:{number}: a row must be a JSON object")
        try:
            questions.append(Question.model_validate(raw))
        except ValidationError as exc:
            raise ConfigError(f"{file.name}:{number}: {exc.errors()[0]['msg']}") from exc
    if not questions:
        raise ConfigError(f"{file}: no questions")
    try:
        return Dataset(name=file.stem, questions=tuple(questions))
    except ValidationError as exc:
        raise ConfigError(f"{file.name}: {exc.errors()[0]['msg']}") from exc


def write_dataset(path: str | Path, dataset: Dataset) -> None:
    rows = [
        json.dumps(question.model_dump(mode="json", exclude_none=True), ensure_ascii=False)
        for question in dataset.questions
    ]
    Path(path).write_text("\n".join(rows) + "\n", encoding="utf-8")


def load_predictions(path: str | Path) -> tuple[Prediction, ...]:
    """Read a recorded prediction set; a malformed line names its line number and stops.

    Recorded predictions make a live answer run reproducible without the model: the same
    file can be rescored and regated by `score`.
    """
    file = Path(path)
    predictions: list[Prediction] = []
    for number, line in enumerate(file.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ConfigError(f"{file.name}:{number}: not JSON ({exc.msg})") from exc
        if not isinstance(raw, dict):
            raise ConfigError(f"{file.name}:{number}: a row must be a JSON object")
        try:
            predictions.append(Prediction.model_validate(raw))
        except ValidationError as exc:
            raise ConfigError(f"{file.name}:{number}: {exc.errors()[0]['msg']}") from exc
    if not predictions:
        raise ConfigError(f"{file}: no predictions")
    return tuple(predictions)


def write_predictions(path: str | Path, predictions: Sequence[Prediction]) -> None:
    """JSONL, one prediction per line: the diffable recording of one run."""
    rows = [
        json.dumps(prediction.model_dump(mode="json", exclude_none=True), ensure_ascii=False)
        for prediction in predictions
    ]
    Path(path).write_text("\n".join(rows) + "\n", encoding="utf-8")


def append_prediction(path: str | Path, prediction: Prediction) -> None:
    """Append one prediction to JSONL, flushing immediately."""
    row = json.dumps(prediction.model_dump(mode="json", exclude_none=True), ensure_ascii=False)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as file:
        file.write(row + "\n")
        file.flush()


def resolve_evidence(
    dataset: Dataset,
    chunks: Sequence[Chunk],
    documents: Sequence[Document] = (),
) -> Dataset:
    """Label `evidence` rows with chunk ids from this ingest; span rows pass through.

    `evidence.document_id` names a document the way a human writes it - the corpus file name,
    while the pipeline uses `Document.id` (a content hash). `documents` carries the alias map;
    a quote that matches nothing is a `ConfigError` naming the question, because silently
    dropping the label would turn a broken dataset into a perfect score.
    """
    if not any(question.evidence for question in dataset.questions):
        return dataset
    aliases = _document_aliases(documents)
    by_document: dict[str, list[Chunk]] = {}
    for chunk in chunks:
        by_document.setdefault(chunk.document_id, []).append(chunk)
    indexes = {doc_id: _DocumentText.build(owned) for doc_id, owned in by_document.items()}

    resolved: list[Question] = []
    for question in dataset.questions:
        if not question.evidence:
            resolved.append(question)
            continue
        chunk_ids: set[str] = set()
        document_ids: set[str] = set()
        for item in question.evidence:
            document_id = aliases.get(item.document_id, item.document_id)
            index = indexes.get(document_id)
            if index is None:
                raise ConfigError(
                    f"{question.id}: evidence document {item.document_id!r} is not in the corpus"
                )
            owners = index.owners(item.quote)
            if not owners:
                raise ConfigError(
                    f"{question.id}: quote not found in {item.document_id} page {item.page}: "
                    f"{item.quote[:60]!r}"
                )
            chunk_ids.update(owners)
            document_ids.add(document_id)
        resolved.append(
            question.model_copy(
                update={
                    "relevant_chunk_ids": tuple(sorted(chunk_ids)),
                    "relevant_doc_ids": tuple(sorted(document_ids)),
                }
            )
        )
    return dataset.model_copy(update={"questions": tuple(resolved)})


def _document_aliases(documents: Sequence[Document]) -> dict[str, str]:
    """`Document.id` plus the corpus file stem, so labels survive a re-ingest."""
    aliases: dict[str, str] = {}
    for document in documents:
        aliases[document.id] = document.id
        aliases[Path(document.source).stem] = document.id
    return aliases


@dataclass(frozen=True, slots=True)
class _DocumentText:
    """All chunk texts of one document, normalised, with a char interval -> chunk map."""

    text: str
    spans: tuple[tuple[int, int, str], ...]

    @classmethod
    def build(cls, chunks: Sequence[Chunk]) -> _DocumentText:
        parts: list[str] = []
        spans: list[tuple[int, int, str]] = []
        position = 0
        for chunk in chunks:
            text = _normalise(chunk.text)
            if not text:
                continue
            spans.append((position, position + len(text), chunk.id))
            parts.append(text)
            position += len(text) + 1
        return cls(text=" ".join(parts), spans=tuple(spans))

    def owners(self, quote: str) -> set[str]:
        """Every chunk the quote covers; a repeated quote labels every occurrence."""
        needle = _normalise(quote)
        found: set[str] = set()
        start = self.text.find(needle)
        while start != -1:
            end = start + len(needle)
            found.update(cid for begin, stop, cid in self.spans if begin < end and stop > start)
            start = self.text.find(needle, start + 1)
        return found


def _normalise(text: str) -> str:
    return " ".join(text.split())


def build_span_dataset(
    name: str,
    documents: Sequence[Document],
    chunks: Sequence[Chunk],
    *,
    per_document: int = 4,
) -> Dataset:
    """Evenly spaced block prefixes, each labelled with the chunks that contain them.

    `per_document` is a sampling budget, not a tuning knob: the same document always yields
    the same spans, so two pipelines are measured on the same question texts. A span that
    repeats inside a document (a running title, a copied clause) is one question: asking it
    twice would weight that text twice and collide on the id.
    """
    if per_document < 1:
        raise ConfigError(f"per_document must be >= 1, got {per_document}")
    by_document: dict[str, list[Chunk]] = {}
    for chunk in chunks:
        by_document.setdefault(chunk.document_id, []).append(chunk)
    for owned in by_document.values():
        owned.sort(key=lambda chunk: chunk.order)

    questions: list[Question] = []
    for document in documents:
        owned = by_document.get(document.id, [])
        merged: dict[str, set[str]] = {}
        for span in _spans(document):
            owners = {chunk.id for chunk in owned if span in chunk.text}
            if owners:
                merged.setdefault(span, set()).update(owners)
        kept = [(span, tuple(sorted(owners))) for span, owners in merged.items()]
        for position in _even(kept, per_document):
            span, owners = kept[position]
            questions.append(
                Question(
                    id=f"{document.id}:{_digest(span)[:16]}",
                    query=span,
                    relevant_chunk_ids=owners,
                    relevant_doc_ids=(document.id,),
                )
            )
    if not questions:
        raise ConfigError(
            "no span survived: every candidate was dropped or split beyond recognition"
        )
    return Dataset(name=name, questions=tuple(questions))


def _spans(document: Document) -> Iterable[str]:
    for page in document.pages:
        for block in page.blocks:
            if block.type not in SPAN_BLOCK_TYPES:
                continue
            span = _span(block.text)
            if span is not None:
                yield span


def _span(text: str) -> str | None:
    stripped = text.strip()
    if len(stripped) < SPAN_MIN_CHARS or "<" in stripped:
        return None
    if len(stripped) <= SPAN_MAX_CHARS:
        return stripped
    cut = stripped.rfind(" ", SPAN_MIN_CHARS, SPAN_MAX_CHARS)
    return stripped[: cut if cut > 0 else SPAN_MAX_CHARS].rstrip()


def _even(items: Sequence[object], count: int) -> list[int]:
    """At most `count` evenly spaced indexes; deterministic for a fixed input length."""
    if not items:
        return []
    if len(items) <= count:
        return list(range(len(items)))
    if count == 1:
        return [0]
    return sorted({round(index * (len(items) - 1) / (count - 1)) for index in range(count)})


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
