#!/usr/bin/env python3
"""Export the wire vocabulary the web client would otherwise re-invent.

The HTTP schema says what a field *is*; it cannot say which tokens a field may hold when
that field is a free `str` on the wire (`Block.type`, `AgentStepView.kind`,
`JobStatus.stage`, `PageReviewView.reasons`), and it does not carry the closed sets that
live beside it (`IngestKind` is a `StrEnum` in `services`, scopes in `services.keys`, the doubt
words in `lib-layout`, the upload formats in `lib-storage`). A client that needs those
tokens today copies them, and the copy is what rots: ADR-0065 moved the provenance list to
the server exactly because a second client must not re-invent it, and the copy in the
browser outlived the move.

This script turns them into one committed TypeScript module. The web build then *imports*
the vocabulary instead of restating it, and `scripts/docs_check.py` fails when the file is
stale - the same gate `schema.d.ts` already has (`make ui-types` + `git diff --exit-code`).

Values are read statically, not imported: the tokens live in five packages, and importing
them would pull pillow and psycopg into a step that compares string lists.
`tests/test_wire_vocab.py` imports the same names and asserts the two readings agree, so
the extractor below cannot drift from the modules it reads.

What belongs here: closed token sets and numeric bounds an adapter must enforce
identically. What does not: display words. A Russian sentence is the adapter's, and a
server selling one would be ARCH033 in reverse; `apps/web/src/lib` keeps the language and
takes the tokens from here.

Usage:
    python scripts/export_wire_vocab.py            # write the file
    python scripts/export_wire_vocab.py --check    # fail when it is stale
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# The reader is a sibling script, not a package module: `scripts/` is put on `sys.path` by
# the Makefile target and by `tests/test_wire_vocab.py`, and the two never disagree about
# where the values come from.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import wire_source
from wire_source import Unreadable, number, text, tokens

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "apps" / "web" / "src" / "lib" / "wire.ts"

CORE_TYPES = ROOT / "packages" / "core" / "src" / "ocrrag_core" / "types.py"
CORE_STAGES = ROOT / "packages" / "core" / "src" / "ocrrag_core" / "stage_kinds.py"
LAYOUT_REVIEW = ROOT / "packages" / "lib-layout" / "src" / "ocrrag_lib_layout" / "review.py"
STORAGE_UPLOADS = ROOT / "packages" / "lib-storage" / "src" / "ocrrag_lib_storage" / "uploads.py"
SERVICES_POLICY = ROOT / "services" / "src" / "ocrrag_services" / "policy.py"
JOBS_MODEL = ROOT / "services" / "src" / "ocrrag_services" / "jobs" / "model.py"
KEYS_MODEL = ROOT / "services" / "src" / "ocrrag_services" / "keys" / "model.py"
SERVICES_JOURNAL = ROOT / "services" / "src" / "ocrrag_services" / "journal.py"
CORE_TITLES = ROOT / "packages" / "core" / "src" / "ocrrag_core" / "titles.py"
SESSION_LOG = ROOT / "packages" / "session-jsonl" / "src" / "ocrrag_session_jsonl" / "log.py"

wire_source.configure(ROOT)


# --- the module ---------------------------------------------------------------

HEADER = """/**
 * The tokens and bounds the API closes, generated from the Python that owns them.
 *
 * Do not edit: `make ui-types` writes this file from `scripts/export_wire_vocab.py`, and
 * `make ui-check` fails when the committed copy is stale. See ADR-0077.
 *
 * It lives in `lib/` and not in `api/` because it is not network code: it is a table of
 * tokens and numbers, and `lib` is where a screen looks for a fact it must not restate.
 *
 * A screen reads this instead of restating a list: a token the server accepts and the web
 * does not know is the difference between a feature and a broken switch, and the OpenAPI
 * schema cannot express it - `IngestKind` and `KNOWN_SCOPES` are closed sets in code, and
 * `Block.type` is a free `string` on the stored-page route.
 *
 * Display words are not here. A Russian sentence is the adapter's (`src/lib`); this module
 * answers only "which tokens exist" and "how far may a number go".
 */
"""


def _array(values: list[str]) -> str:
    """An `as const` tuple, one token per line, so a diff names the token that moved.

    `// prettier-ignore` is part of the output: the web formatter would fold a short list
    into one line, and then adding a token rewrites the line instead of adding one, which
    is exactly the diff a reviewer needs to read.
    """
    lines = [f"  '{value}'," for value in values]
    return "\n".join(["[", *lines, "] as const"])


# The numeric bounds, kept beside the renderer rather than inside it: the table is data
# (which constant, in which module, for which sentence) and it outgrew the function that
# prints it. A bound added here is a bound the browser enforces without a second copy.
BOUNDS: dict[str, tuple[Path, str, str]] = {
    "maxFeedbackCommentChars": (SERVICES_POLICY, "MAX_FEEDBACK_COMMENT_CHARS", "Comment size."),
    "maxSpecialistAnswerChars": (
        SERVICES_POLICY,
        "MAX_SPECIALIST_ANSWER_CHARS",
        "services.policy: the Quality Service's ruling.",
    ),
    "maxSectionRefChars": (
        SERVICES_POLICY,
        "MAX_SECTION_REF_CHARS",
        "services.policy: the paragraph a ruling points at.",
    ),
    "maxRegulationRefChars": (
        SERVICES_POLICY,
        "MAX_REGULATION_REF_CHARS",
        "services.policy: the regulation a ruling explains.",
    ),
    "maxUploadBytes": (STORAGE_UPLOADS, "MAX_UPLOAD_BYTES", "lib-storage: bytes of one file."),
    "minSearchK": (SERVICES_POLICY, "MIN_SEARCH_K", "services.policy: smallest window."),
    "defaultSearchK": (SERVICES_POLICY, "DEFAULT_SEARCH_K", "services.policy: default window."),
    "maxSearchK": (SERVICES_POLICY, "MAX_SEARCH_K", "services.policy: widest window."),
    "maxSearchCandidates": (
        SERVICES_POLICY,
        "MAX_SEARCH_CANDIDATES",
        "services.policy: pool a reranker may see.",
    ),
    "defaultPageSize": (SERVICES_POLICY, "DEFAULT_PAGE_SIZE", "services.policy: one page."),
    "maxPageSize": (SERVICES_POLICY, "MAX_PAGE_SIZE", "services.policy: largest page."),
    "defaultPageMaxSide": (
        SERVICES_POLICY,
        "DEFAULT_PAGE_MAX_SIDE",
        "services.policy: default raster long side.",
    ),
    "maxPageMaxSide": (
        SERVICES_POLICY,
        "MAX_PAGE_MAX_SIDE",
        "services.policy: largest raster long side.",
    ),
    "maxTitleLength": (
        CORE_TITLES,
        "MAX_TITLE_LENGTH",
        "core.titles: characters in a document name the server accepts.",
    ),
    "maxDocumentTitleChars": (
        SERVICES_POLICY,
        "MAX_DOCUMENT_TITLE_CHARS",
        "services.policy: characters in a rename the server accepts.",
    ),
    "sessionTitleChars": (
        SERVICES_JOURNAL,
        "TITLE_CHARS",
        "services.journal: characters in a dialogue name.",
    ),
    "maxDocumentAttrs": (
        SERVICES_POLICY,
        "MAX_DOCUMENT_ATTRS",
        "services.policy: tags one document may carry.",
    ),
    "maxDocumentAttrChars": (
        SERVICES_POLICY,
        "MAX_DOCUMENT_ATTR_CHARS",
        "services.policy: characters in one tag.",
    ),
    "maxFilterDocuments": (
        SERVICES_POLICY,
        "MAX_FILTER_DOCUMENTS",
        "services.policy: documents one filter may name.",
    ),
    "defaultKeyTtlDays": (
        KEYS_MODEL,
        "DEFAULT_KEY_TTL_DAYS",
        "services.keys: lifetime of a key issued without one.",
    ),
    "maxKeyTtlDays": (
        KEYS_MODEL,
        "DEFAULT_MAX_KEY_TTL_DAYS",
        "services.keys: the ceiling a deployment may lower; `/info` has the real one.",
    ),
}


def render() -> str:
    blocks: list[str] = [HEADER.rstrip("\n"), ""]

    def emit(name: str, doc: str, values: list[str]) -> None:
        blocks.extend(
            [f"/** {doc} */", "// prettier-ignore", f"export const {name} = {_array(values)}", ""]
        )

    emit(
        "BLOCK_TYPES",
        "`BlockType` (core): what OCR may call a block on the wire.",
        tokens(CORE_TYPES, "BlockType"),
    )
    emit(
        "STEP_KINDS",
        "`StepKind` (core): every move a turn reports, in vocabulary order.",
        tokens(CORE_TYPES, "StepKind"),
    )
    emit(
        "SCORE_KINDS",
        "`ScoreKind` (core): how a hit was scored; two kinds are never compared.",
        tokens(CORE_TYPES, "ScoreKind"),
    )
    emit(
        "SOURCE_KINDS",
        "`SourceKind` (core): how bytes entered the index; `''` means it was not recorded.",
        tokens(CORE_TYPES, "SourceKind"),
    )
    emit(
        "TITLE_SOURCES",
        "`TitleSource` (core): whose name is on the document; `''` means neither.",
        tokens(CORE_TYPES, "TitleSource"),
    )
    emit(
        "INGEST_STAGES",
        "`IngestStage` (core): the step an ingest is about to run.",
        tokens(CORE_TYPES, "IngestStage"),
    )
    emit(
        "INGEST_NOTICE_KINDS",
        "`IngestNoticeKind` (core): why an ingest departed from the plain path.",
        tokens(CORE_TYPES, "IngestNoticeKind"),
    )
    emit(
        "STAGE_PORTS",
        "`STAGE_KINDS` (core): the ports a spec may compose, in composition order.",
        tokens(CORE_STAGES, "STAGE_KINDS"),
    )
    emit(
        "CAPABILITY_PORTS",
        "`CAPABILITY_PORTS` (core): ports a stage may implement but never composes alone.",
        tokens(CORE_STAGES, "CAPABILITY_PORTS"),
    )
    emit(
        "INGEST_KINDS",
        "`IngestKind` (services): what a job on the queue can be; a turn is not one of them.",
        tokens(JOBS_MODEL, "IngestKind"),
    )
    emit(
        "JOB_STATES",
        "`JobState` (services): the states a job moves through.",
        tokens(JOBS_MODEL, "JobState"),
    )
    emit(
        "DOUBT_REASONS",
        "`DOUBT_ORDER` (lib-layout): why a page is worth a look, worst first.",
        tokens(LAYOUT_REVIEW, "DOUBT_ORDER"),
    )
    emit(
        "SCOPES",
        "`KNOWN_SCOPES` (services.keys): every right a key may be granted.",
        tokens(KEYS_MODEL, "KNOWN_SCOPES"),
    )
    emit(
        "ORIGIN_TOKENS",
        "`ORIGIN_TOKENS` (services.policy): the origin buckets a corpus filter may name.",
        tokens(SERVICES_POLICY, "ORIGIN_TOKENS"),
    )
    emit(
        "PROVENANCE_ATTRS",
        (
            "`PROVENANCE_ATTRS` (services.policy): "
            "`attrs` keys that are the pipeline's, not a reader's."
        ),
        tokens(SERVICES_POLICY, "PROVENANCE_ATTRS"),
    )
    emit(
        "UPLOAD_MEDIA_TYPES",
        "`UPLOAD_MEDIA_TYPES` (lib-storage): the formats an upload may be.",
        tokens(STORAGE_UPLOADS, "UPLOAD_MEDIA_TYPES"),
    )
    blocks.extend(
        [
            (
                "/** The bounds every adapter enforces identically: "
                "a client prefilters, never guesses. */"
            ),
            "export const BOUNDS = {",
        ]
    )
    for key, (path, name, doc) in BOUNDS.items():
        blocks.extend([f"  /** {doc} */", f"  {key}: {number(path, name)},"])
    blocks.extend(["}", ""])

    # A pattern is exported as a string, not as a regular expression: the client compiles
    # it, so a change on the server reaches the browser as a change here and never as two
    # spellings of one rule that disagree about a hyphen.
    blocks.extend(
        [
            "/** Server-side patterns a client compiles instead of restating. */",
            "export const PATTERNS = {",
            "  /** packages/session-jsonl: what a session id may be; the client mints some. */",
            f"  sessionId: '{text(SESSION_LOG, 'SESSION_ID_PATTERN')}',",
            "}",
            "",
        ]
    )
    return "\n".join(blocks)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="export the web wire vocabulary")
    parser.add_argument(
        "--check", action="store_true", help="exit 1 when the committed file is stale"
    )
    args = parser.parse_args(argv)

    try:
        rendered = render()
    except Unreadable as error:
        print(f"wire vocabulary: {error}", file=sys.stderr)
        return 2

    if args.check:
        if not TARGET.exists():
            print(f"wire vocabulary: {TARGET} is missing, run `make ui-types`", file=sys.stderr)
            return 1
        if TARGET.read_text(encoding="utf-8") != rendered:
            where = TARGET.relative_to(ROOT)
            print(f"wire vocabulary: {where} is stale, run `make ui-types`", file=sys.stderr)
            return 1
        return 0

    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(rendered, encoding="utf-8")
    print(f"wrote {TARGET.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
