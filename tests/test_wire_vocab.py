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
        (export.SERVICES_POLICY, "ocrrag_services.policy", "MIN_SEARCH_K"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "DEFAULT_SEARCH_K"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "MAX_SEARCH_K"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "MAX_SEARCH_CANDIDATES"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "DEFAULT_PAGE_SIZE"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "MAX_PAGE_SIZE"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "DEFAULT_PAGE_MAX_SIDE"),
        (export.SERVICES_POLICY, "ocrrag_services.policy", "MAX_PAGE_MAX_SIDE"),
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
