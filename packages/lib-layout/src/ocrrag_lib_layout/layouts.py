"""Page versions on disk: a person's correction must outlive the ingest that ignored it.

The correction is not a chunk edit (ADR-0044): it is the page as a human left it, stored
next to an append-only audit log, and applied before the chunker on every ingest. Two
properties follow from that and are enforced here rather than in the UI:

- **A version is a whole page.** Re-recognition renumbers blocks, so a patch anchored to a
  block id would attach itself to a neighbour after one re-read. Nothing is merged.
- **A revision is checked, not a lock.** `PUT` carries the revision the caller saw; a stale
  one is a `409`, because the alternative is a second person's correction disappearing
  without anyone noticing.

Storage is one JSON document replaced atomically (`tmp` + `fsync` + `os.replace`), next to
`layout-audit.jsonl`, exactly like the keys file. The API is a single process with an
in-process job queue; a multi-replica deployment needs a database, and that is a different
decision.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Protocol, runtime_checkable

from ocrrag_core import OcrRagError, Page, PageVersion
from pydantic import BaseModel, ConfigDict

from ocrrag_lib_fsutil import ensure_private_dir, open_private

logger = logging.getLogger(__name__)

LAYOUTS_FILE_ENV: Final[str] = "OCRAG_LAYOUTS_FILE"
DEFAULT_LAYOUTS_PATH: Final[Path] = Path.home() / ".local" / "share" / "ocrrag" / "layouts.json"
AUDIT_NAME: Final[str] = "layout-audit.jsonl"


def default_layouts_path() -> Path:
    """Where corrected pages live: `OCRAG_LAYOUTS_FILE`, else the user's data directory.

    Resolved at call time, so a test or a supervisor can redirect the whole process without
    reloading the module. An explicit path passed to a store always wins.
    """
    configured = os.environ.get(LAYOUTS_FILE_ENV, "").strip()
    return Path(configured).expanduser() if configured else DEFAULT_LAYOUTS_PATH


MAX_BLOCKS: Final[int] = 5000
MAX_AUDIT: Final[int] = 500


class LayoutFailure(OcrRagError):
    """Base for the ways a layout write can be refused.

    A domain error, not a bare `Exception`: the API maps failures by type, and a caller
    that catches `OcrRagError` must not silently miss a stale revision or a broken file.
    """


class LayoutNotFound(LayoutFailure):
    """No version for this page: there is nothing to return to the machine."""


class LayoutConflict(LayoutFailure):
    """The caller's revision is not the current one: someone else corrected this page."""


class LayoutInvalid(LayoutFailure):
    """The request itself is unusable: a page index nobody has, an empty page, no author."""


class AuditEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    at: str
    actor: str
    action: str
    document_id: str
    page: int
    revision: int
    blocks: int = 0


@runtime_checkable
class LayoutStore(Protocol):
    """Page versions and their audit trail; the file below is one adapter.

    `versions` returns an empty tuple for an unknown document, never None. `put` stores
    `expected_revision + 1` and refuses a stale revision instead of overwriting the page.
    `delete` returns the revision it dropped; `forget` returns the number of versions it
    dropped. Both leave the other pages and documents alone.
    """

    def versions(self, document_id: str) -> tuple[PageVersion, ...]: ...

    def revision(self, document_id: str, page_index: int) -> int: ...

    def history(self, limit: int = 50) -> tuple[AuditEvent, ...]: ...

    def put(
        self,
        document_id: str,
        page: Page,
        *,
        expected_revision: int,
        author: str,
        machine_hash: str = "",
        provenance: str = "human",
    ) -> PageVersion: ...

    def delete(self, document_id: str, page_index: int, *, expected_revision: int) -> int: ...

    def forget(self, document_id: str) -> int: ...


class FileLayoutStore:
    """Versions in memory, one file on disk, one line per write in the audit log."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = Path(path) if path is not None else default_layouts_path()
        self._audit_path = self._path.with_name(AUDIT_NAME)
        self._versions: list[PageVersion] = []
        self._loaded = False

    # Reading ---------------------------------------------------------------------------

    def versions(self, document_id: str) -> tuple[PageVersion, ...]:
        """Every revision of every corrected page of one document, oldest first."""
        self._load()
        return tuple(version for version in self._versions if version.document_id == document_id)

    def revision(self, document_id: str, page_index: int) -> int:
        """The revision a client must echo back: 0 when the page is still the machine's."""
        return max(
            (
                version.revision
                for version in self.versions(document_id)
                if version.page_index == page_index
            ),
            default=0,
        )

    def history(self, limit: int = 50) -> tuple[AuditEvent, ...]:
        if not self._audit_path.exists():
            return ()
        try:
            lines = self._audit_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return ()
        events: list[AuditEvent] = []
        for line in reversed(lines[-limit:]):
            try:
                events.append(AuditEvent.model_validate_json(line))
            except ValueError:
                continue
        return tuple(events)

    # Writing ---------------------------------------------------------------------------

    def put(
        self,
        document_id: str,
        page: Page,
        *,
        expected_revision: int,
        author: str,
        machine_hash: str = "",
        provenance: str = "human",
    ) -> PageVersion:
        """Store `page` as revision `expected_revision + 1`, or refuse a stale writer."""
        self._load()
        if not document_id:
            raise LayoutInvalid("document_id is empty")
        if page.index < 0:
            raise LayoutInvalid("page index is negative")
        if not page.blocks:
            raise LayoutInvalid("a page without blocks is a deletion, not a correction")
        if len(page.blocks) > MAX_BLOCKS:
            raise LayoutInvalid(f"a page with more than {MAX_BLOCKS} blocks is not a correction")
        current = self.revision(document_id, page.index)
        if expected_revision != current:
            raise LayoutConflict(
                f"page {page.index} is at revision {current}, not {expected_revision}"
            )
        version = PageVersion(
            document_id=document_id,
            page=page,
            revision=current + 1,
            author=author,
            at=datetime.now(UTC),
            provenance=provenance,  # type: ignore[arg-type]
            machine_hash=machine_hash,
        )
        self._versions.append(version)
        try:
            self._flush()
        except OSError as exc:
            # A write that never reached the disk did not happen: leaving the version in
            # memory would answer the next writer with a 409 for a revision nobody can read.
            self._versions.pop()
            raise LayoutInvalid(f"cannot write {self._path}: {exc}") from exc
        self._audit("put", version)
        return version

    def delete(self, document_id: str, page_index: int, *, expected_revision: int) -> int:
        """Return a page to the machine variant: drop its versions, keep the audit line."""
        self._load()
        current = self.revision(document_id, page_index)
        if current == 0:
            raise LayoutNotFound(f"page {page_index} of {document_id} is not corrected")
        if expected_revision != current:
            raise LayoutConflict(
                f"page {page_index} is at revision {current}, not {expected_revision}"
            )
        previous = self._versions
        self._versions = [
            version
            for version in self._versions
            if not (version.document_id == document_id and version.page_index == page_index)
        ]
        try:
            self._flush()
        except OSError as exc:
            self._versions = previous
            raise LayoutInvalid(f"cannot write {self._path}: {exc}") from exc
        self._audit(
            "delete",
            PageVersion(document_id=document_id, page=Page(index=page_index), revision=current),
        )
        return current

    def forget(self, document_id: str) -> int:
        """Drop every version of a document, for when the document itself is gone.

        A document id is a content hash, so re-uploading the same bytes gives the same id
        back. Keeping its corrections would bring a person's page back into a document
        nobody corrected — the versions belong to the document, not to the bytes.
        """
        self._load()
        dropped = [version for version in self._versions if version.document_id == document_id]
        if not dropped:
            return 0
        previous = self._versions
        self._versions = [
            version for version in self._versions if version.document_id != document_id
        ]
        try:
            self._flush()
        except OSError as exc:
            self._versions = previous
            raise LayoutInvalid(f"cannot write {self._path}: {exc}") from exc
        self._audit(
            "forget",
            PageVersion(document_id=document_id, page=Page(index=0), revision=len(dropped)),
        )
        return len(dropped)

    # Disk ------------------------------------------------------------------------------

    def _load(self) -> None:
        if self._loaded:
            return
        if not self._path.exists():
            self._loaded = True
            return
        try:
            payload = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            # A broken versions file must stop the API like a broken keys file does: serving
            # the machine's reading as if nobody had corrected it is the silent lie here.
            # `_loaded` stays false on purpose: a failed read is not a read, so the second
            # caller gets the same refusal instead of an empty store.
            raise LayoutInvalid(f"cannot read {self._path}: {exc}") from exc
        rows = payload.get("versions") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            raise LayoutInvalid(f"{self._path} has no versions list")
        self._versions = [PageVersion.model_validate(row) for row in rows]
        self._loaded = True

    def _flush(self) -> None:
        payload = {
            "version": 1,
            "versions": [version.model_dump(mode="json") for version in self._versions],
        }
        ensure_private_dir(self._path.parent)
        temporary = self._path.with_suffix(".json.tmp")
        with open_private(temporary, "w") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        # 0600 is set on the temp file, so the rename preserves it on the destination.
        os.replace(temporary, self._path)

    def _audit(self, action: str, version: PageVersion) -> None:
        event = AuditEvent(
            at=datetime.now(UTC).isoformat(timespec="seconds"),
            actor=version.author or "unknown",
            action=action,
            document_id=version.document_id,
            page=version.page_index,
            revision=version.revision,
            blocks=len(version.page.blocks),
        )
        try:
            ensure_private_dir(self._audit_path.parent)
            with open_private(self._audit_path, "a") as handle:
                handle.write(event.model_dump_json() + "\n")
        except OSError as exc:
            # A correction that succeeded must not fail on its log line: the versions file is
            # the record, and a missing audit entry is visible as a gap.
            logger.warning("layout audit entry not written: %s", exc)


def versions_for_pages(
    store: LayoutStore, document_id: str, pages: Sequence[Page]
) -> tuple[PageVersion, ...]:
    """The versions that would change any of `pages`: what a re-ingest has to apply."""
    wanted = {page.index for page in pages}
    return tuple(version for version in store.versions(document_id) if version.page_index in wanted)


__all__ = [
    "DEFAULT_LAYOUTS_PATH",
    "LAYOUTS_FILE_ENV",
    "AuditEvent",
    "FileLayoutStore",
    "LayoutConflict",
    "LayoutFailure",
    "LayoutInvalid",
    "LayoutNotFound",
    "LayoutStore",
    "default_layouts_path",
    "versions_for_pages",
]
