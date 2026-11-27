"""Page versions: a revision is checked, a delete returns the page to the machine."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from ocrrag_core import (
    Block,
    Document,
    OcrRagError,
    Page,
    PageVersion,
    apply_page_versions,
)
from ocrrag_core.conformance import check_layout_store
from ocrrag_lib_fsutil import modes_enforced
from ocrrag_lib_layout import (
    FileLayoutStore as LayoutStore,
)
from ocrrag_lib_layout import (
    LayoutConflict,
    LayoutInvalid,
    LayoutNotFound,
    versions_for_pages,
)

# Windows has no POSIX permission bits (ACLs decide): these tests assert what the
# platform cannot hold, so they run where the modes are real.
POSIX_MODES = pytest.mark.skipif(
    not modes_enforced(), reason="POSIX permission bits are not enforced on Windows"
)


@pytest.fixture
def leaky_umask() -> Iterator[None]:
    """`open` would create a 0644 file here; the mode must come from the writer."""
    previous = os.umask(0o022)
    try:
        yield
    finally:
        os.umask(previous)


def _mode(path: Path) -> int:
    return path.stat().st_mode & 0o777


def _page(index: int = 0, *texts: str) -> Page:
    return Page(
        index=index,
        width=1000,
        height=1000,
        blocks=tuple(Block(id=f"{index}:{i}", text=text) for i, text in enumerate(texts)),
    )


@pytest.fixture
def store(tmp_path: Path) -> LayoutStore:
    return LayoutStore(tmp_path / "layouts.json")


def test_a_correction_survives_a_reload(tmp_path: Path) -> None:
    store = LayoutStore(tmp_path / "layouts.json")
    stored = store.put("doc-1", _page(0, "исправленный"), expected_revision=0, author="key:k1")

    reopened = LayoutStore(tmp_path / "layouts.json")

    assert reopened.versions("doc-1") == (stored,)
    assert reopened.revision("doc-1", 0) == 1


def test_a_stale_revision_is_refused_not_overwritten(store: LayoutStore) -> None:
    store.put("doc-1", _page(0, "первый"), expected_revision=0, author="key:k1")

    with pytest.raises(LayoutConflict):
        store.put("doc-1", _page(0, "второй"), expected_revision=0, author="key:k2")

    assert store.revision("doc-1", 0) == 1
    assert store.versions("doc-1")[0].page.blocks[0].text == "первый"


def test_the_second_writer_wins_only_with_the_revision_it_saw(store: LayoutStore) -> None:
    store.put("doc-1", _page(0, "первый"), expected_revision=0, author="key:k1")

    second = store.put("doc-1", _page(0, "второй"), expected_revision=1, author="key:k2")

    assert second.revision == 2
    assert store.revision("doc-1", 0) == 2
    applied = apply_page_versions(
        Document(id="doc-1", source="s", content_hash="h", pages=(_page(0, "машинный"),)),
        list(store.versions("doc-1")),
    )
    assert applied.pages[0].blocks[0].text == "второй"


def test_delete_returns_the_page_to_the_machine(store: LayoutStore) -> None:
    store.put("doc-1", _page(0, "исправленный"), expected_revision=0, author="key:k1")

    revision = store.delete("doc-1", 0, expected_revision=1)

    assert revision == 1
    assert store.versions("doc-1") == ()
    assert store.revision("doc-1", 0) == 0


def test_delete_of_an_uncorrected_page_is_not_found(store: LayoutStore) -> None:
    with pytest.raises(LayoutNotFound):
        store.delete("doc-1", 0, expected_revision=0)


def test_delete_with_a_stale_revision_is_a_conflict(store: LayoutStore) -> None:
    store.put("doc-1", _page(0, "исправленный"), expected_revision=0, author="key:k1")

    with pytest.raises(LayoutConflict):
        store.delete("doc-1", 0, expected_revision=0)

    assert store.revision("doc-1", 0) == 1


def test_an_empty_page_is_not_a_correction(store: LayoutStore) -> None:
    with pytest.raises(LayoutInvalid):
        store.put("doc-1", _page(0), expected_revision=0, author="key:k1")


def test_a_layout_refusal_is_a_domain_error(store: LayoutStore) -> None:
    """The API maps failures by type; a bare `Exception` would bypass every handler."""
    with pytest.raises(OcrRagError) as caught:
        store.put("doc-1", _page(0), expected_revision=0, author="key:k1")

    assert isinstance(caught.value, LayoutInvalid)


def test_every_write_leaves_one_audit_line(tmp_path: Path) -> None:
    store = LayoutStore(tmp_path / "layouts.json")
    store.put("doc-1", _page(0, "правка"), expected_revision=0, author="key:k1")
    store.delete("doc-1", 0, expected_revision=1)

    events = store.history()

    assert [(event.action, event.page, event.revision) for event in events] == [
        ("delete", 0, 1),
        ("put", 0, 1),
    ]
    assert events[1].actor == "key:k1"


def test_a_broken_versions_file_stops_the_store(tmp_path: Path) -> None:
    path = tmp_path / "layouts.json"
    path.write_text("{ not json", encoding="utf-8")
    store = LayoutStore(path)

    with pytest.raises(LayoutInvalid):
        store.versions("doc-1")
    # A failed read is not a read: the second caller gets the same refusal, not an empty
    # store that would quietly serve the machine's pages as if nobody had corrected them.
    with pytest.raises(LayoutInvalid):
        store.versions("doc-1")


def test_a_write_that_never_reached_the_disk_did_not_happen(
    store: LayoutStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_flush() -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(store, "_flush", broken_flush)

    with pytest.raises(LayoutInvalid):
        store.put("doc-1", _page(0, "правка"), expected_revision=0, author="key:k1")

    # Nothing was stored, so the page is still at revision 0 and the next writer's echo of
    # «0» is accepted instead of being told it is stale.
    assert store.revision("doc-1", 0) == 0
    assert store.versions("doc-1") == ()


def test_forgetting_a_document_drops_its_versions(store: LayoutStore) -> None:
    store.put("doc-1", _page(0, "правка"), expected_revision=0, author="key:k1")
    store.put("doc-2", _page(0, "другая"), expected_revision=0, author="key:k1")

    dropped = store.forget("doc-1")

    assert dropped == 1
    assert store.versions("doc-1") == ()
    assert len(store.versions("doc-2")) == 1
    assert [event.action for event in store.history(limit=2)] == ["forget", "put"]


def test_a_page_index_the_document_does_not_have_is_not_invented(store: LayoutStore) -> None:
    store.put("doc-1", _page(9, "фантом"), expected_revision=0, author="key:k1")

    applied = apply_page_versions(
        Document(id="doc-1", source="s", content_hash="h", pages=(_page(0, "машинный"),)),
        list(store.versions("doc-1")),
    )

    assert [page.index for page in applied.pages] == [0]
    assert applied.pages[0].blocks[0].text == "машинный"


def test_versions_for_pages_keeps_only_the_pages_in_hand(store: LayoutStore) -> None:
    store.put("doc-1", _page(0, "ноль"), expected_revision=0, author="key:k1")
    store.put("doc-1", _page(5, "пять"), expected_revision=0, author="key:k1")

    wanted = versions_for_pages(store, "doc-1", [_page(5, "машинный")])

    assert [version.page_index for version in wanted] == [5]


def test_the_file_on_disk_names_its_format(tmp_path: Path) -> None:
    path = tmp_path / "layouts.json"
    LayoutStore(path).put("doc-1", _page(0, "правка"), expected_revision=0, author="key:k1")

    payload = json.loads(path.read_text(encoding="utf-8"))

    assert payload["version"] == 1
    assert payload["versions"][0]["page"]["index"] == 0


@POSIX_MODES
def test_the_versions_file_audit_log_and_directory_are_owner_only(
    tmp_path: Path, leaky_umask: None
) -> None:
    root = tmp_path / "ocrrag"
    store = LayoutStore(root / "layouts.json")
    store.put("doc-1", _page(0, "правка"), expected_revision=0, author="key:k1")

    assert _mode(root / "layouts.json") == 0o600
    assert _mode(root / "layout-audit.jsonl") == 0o600
    assert _mode(root) == 0o700


@POSIX_MODES
def test_rewriting_a_permissive_versions_file_and_audit_tightens_them(
    tmp_path: Path, leaky_umask: None
) -> None:
    path = tmp_path / "layouts.json"
    audit = tmp_path / "layout-audit.jsonl"
    store = LayoutStore(path)
    store.put("doc-1", _page(0, "первая"), expected_revision=0, author="key:k1")
    os.chmod(path, 0o644)
    os.chmod(audit, 0o644)

    store.put("doc-1", _page(0, "вторая"), expected_revision=1, author="key:k2")

    assert _mode(path) == 0o600
    assert _mode(audit) == 0o600


def test_layout_store_conforms(tmp_path: Path) -> None:
    check_layout_store(LayoutStore(tmp_path / "layouts.json"))


class _NullVersionsLayoutStore(LayoutStore):
    """versions() returns None for an unknown document: a caller iterating it crashes."""

    def versions(self, document_id: str) -> tuple[PageVersion, ...]:
        found = super().versions(document_id)
        return found if found else None  # type: ignore[return-value]


class _AlwaysOverwriteLayoutStore(LayoutStore):
    """A stale writer is accepted: the correction the caller never saw disappears."""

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
        del expected_revision
        return super().put(
            document_id,
            page,
            expected_revision=self.revision(document_id, page.index),
            author=author,
            machine_hash=machine_hash,
            provenance=provenance,
        )


class _LeakyForgetLayoutStore(LayoutStore):
    """forget() drops every corrected document, not only the one that was deleted."""

    def forget(self, document_id: str) -> int:
        dropped = super().forget(document_id)
        for event in super().history(500):
            if event.action == "put" and event.document_id != document_id:
                super().forget(event.document_id)
        return dropped


class _RepeatingForgetLayoutStore(LayoutStore):
    """forget() reports a drop every time: a retry cannot be told from a first try."""

    def forget(self, document_id: str) -> int:
        dropped = super().forget(document_id)
        return dropped or 1


def test_layout_conformance_catches_none_instead_of_an_empty_tuple(tmp_path: Path) -> None:
    with pytest.raises(AssertionError, match="not None"):
        check_layout_store(_NullVersionsLayoutStore(tmp_path / "layouts.json"))


def test_layout_conformance_catches_a_stale_write_that_overwrites(tmp_path: Path) -> None:
    with pytest.raises(AssertionError, match="stale expected_revision"):
        check_layout_store(_AlwaysOverwriteLayoutStore(tmp_path / "layouts.json"))


def test_layout_conformance_catches_a_leaked_document(tmp_path: Path) -> None:
    with pytest.raises(AssertionError, match="leaked another document"):
        check_layout_store(_LeakyForgetLayoutStore(tmp_path / "layouts.json"))


def test_layout_conformance_catches_a_forget_that_is_not_idempotent(tmp_path: Path) -> None:
    with pytest.raises(AssertionError, match="repeated forget"):
        check_layout_store(_RepeatingForgetLayoutStore(tmp_path / "layouts.json"))
