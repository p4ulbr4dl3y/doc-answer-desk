"""The web vocabulary is a copy of Python constants, so the copy needs a guard.

`scripts/export_wire_vocab.py` reads those constants out of the source instead of importing
them: they live in five packages, and importing them would drag pillow and psycopg into a
string comparison. Reading source is the kind of cleverness that quietly stops being true -
an `if` around a constant, a value built by a helper, a name that moves - and the exporter
would then write a plausible list nobody re-read.

This test imports the very names it uses and asserts the static reading agrees. It is not a
second copy of the values: nothing here says what the tokens are, only that both readers see
the same ones, in the same order.
"""

from __future__ import annotations

import importlib
import pathlib
import sys
import typing

import pytest

SCRIPTS = pathlib.Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

export = importlib.import_module("export_wire_vocab")


def tokens_of(module: str, name: str) -> list[str]:
    """The value as the module itself has it, whatever shape it was declared in."""
    value = getattr(importlib.import_module(module), name)
    args = typing.get_args(value)
    if args:
        return [str(item) for item in args]
    if isinstance(value, type):  # a `StrEnum`: the member values are the tokens
        return [member.value for member in value]
    if isinstance(value, (set, frozenset)):  # no order of its own: the exporter sorts it
        return sorted(str(item) for item in value)
    return [str(item) for item in value]


@pytest.mark.parametrize(
    ("path", "module", "name"),
    [
        (export.CORE_TYPES, "ocrrag_core.types", "BlockType"),
        (export.CORE_TYPES, "ocrrag_core.types", "StepKind"),
        (export.CORE_TYPES, "ocrrag_core.types", "ScoreKind"),
        (export.CORE_TYPES, "ocrrag_core.types", "SourceKind"),
        (export.CORE_TYPES, "ocrrag_core.types", "TitleSource"),
        (export.CORE_TYPES, "ocrrag_core.types", "IngestStage"),
        (export.CORE_TYPES, "ocrrag_core.types", "IngestNoticeKind"),
        (export.CORE_STAGES, "ocrrag_core.stage_kinds", "STAGE_KINDS"),
        (export.CORE_STAGES, "ocrrag_core.stage_kinds", "CAPABILITY_PORTS"),
        (export.JOBS_MODEL, "ocrrag_services.jobs", "JobKind"),
        (export.JOBS_MODEL, "ocrrag_services.jobs", "JobState"),
        (export.LAYOUT_REVIEW, "ocrrag_lib_layout", "DOUBT_ORDER"),
        (export.KEYS_MODEL, "ocrrag_services.keys", "KNOWN_SCOPES"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "ORIGIN_TOKENS"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "PROVENANCE_ATTRS"),
        (export.STORAGE_UPLOADS, "ocrrag_lib_storage", "UPLOAD_MEDIA_TYPES"),
    ],
)
def test_the_reader_sees_the_same_tokens_the_module_has(
    path: pathlib.Path, module: str, name: str
) -> None:
    assert export.tokens(path, name) == tokens_of(module, name)


@pytest.mark.parametrize(
    ("path", "module", "name"),
    [
        (export.STORAGE_UPLOADS, "ocrrag_lib_storage", "MAX_UPLOAD_BYTES"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "MAX_FEEDBACK_COMMENT_CHARS"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "MAX_SPECIALIST_ANSWER_CHARS"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "MAX_SECTION_REF_CHARS"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "MAX_REGULATION_REF_CHARS"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "MIN_SEARCH_K"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "DEFAULT_SEARCH_K"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "MAX_SEARCH_K"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "MAX_SEARCH_CANDIDATES"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "DEFAULT_PAGE_SIZE"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "MAX_PAGE_SIZE"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "DEFAULT_PAGE_MAX_SIDE"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "MAX_PAGE_MAX_SIDE"),
        (export.CORE_TITLES, "ocrrag_core.titles", "MAX_TITLE_LENGTH"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "MAX_DOCUMENT_TITLE_CHARS"),
        (export.SERVICES_JOURNAL, "ocrrag_services.journal", "TITLE_CHARS"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "MAX_DOCUMENT_ATTRS"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "MAX_DOCUMENT_ATTR_CHARS"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "MAX_FILTER_DOCUMENTS"),
        (export.KEYS_MODEL, "ocrrag_services.keys", "DEFAULT_KEY_TTL_DAYS"),
        (export.KEYS_MODEL, "ocrrag_services.keys", "DEFAULT_MAX_KEY_TTL_DAYS"),
    ],
)
def test_the_reader_sees_the_same_numbers_the_module_has(
    path: pathlib.Path, module: str, name: str
) -> None:
    assert export.number(path, name) == getattr(importlib.import_module(module), name)


def test_the_committed_vocabulary_is_what_the_exporter_writes() -> None:
    """The same gate `make ui-check` runs, so a stale file fails in Python CI too."""
    assert export.TARGET.read_text(encoding="utf-8") == export.render()


def test_a_constant_the_reader_cannot_read_is_an_error_not_a_guess() -> None:
    """A shape the extractor does not understand must stop the export, not be skipped."""
    with pytest.raises(export.Unreadable):
        export.tokens(export.SERVICES_POLICY, "NOT_A_CONSTANT")
    with pytest.raises(export.Unreadable):
        export.number(export.SERVICES_POLICY, "CorpusSort")  # a Literal, not a bound


def test_a_pattern_reaches_the_client_as_the_string_the_server_compiles() -> None:
    """`PATTERNS.sessionId` is the server's `SESSION_ID_PATTERN`, not a second spelling.

    The client mints session ids, so it needs the rule; a regular expression written out in
    TypeScript and kept honest by a test is a copy that can be skipped. This one is compiled
    from the same string, and this reads that string back out of the generated file.
    """
    rendered = export.render()
    pattern = importlib.import_module("ocrrag_session_jsonl").SESSION_ID_PATTERN
    assert f"sessionId: '{pattern}'," in rendered


def test_a_reexported_constant_is_read_where_it_is_written() -> None:
    """`from ocrrag_core import MAX_TITLE_LENGTH` lands on `titles.py`, not on the re-export.

    The exporter used to follow a re-export into the package `__init__` and then lose the
    trail; following it wrongly is how a bound silently stops being exported at all.
    """
    assert export.number(export.SERVICES_POLICY, "MAX_DOCUMENT_TITLE_CHARS") == 300
    assert export.number(export.CORE_TITLES, "MAX_TITLE_LENGTH") == 300
