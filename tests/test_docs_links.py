"""Navigation links are portable; external links and headings are outside this check."""

from pathlib import Path

from scripts.docs_check import check_navigation_links


def test_navigation_links_accept_relative_paths_fragments_and_external_urls(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "target file.md").write_text("# target\n")
    (tmp_path / "index.md").write_text(
        "[doc](docs/target%20file.md#section) [self](#top) "
        "[web](https://example.com/page) [email](mailto:docs@example.com)\n"
    )
    errors: list[str] = []

    check_navigation_links(tmp_path, ("index.md",), errors)

    assert errors == []


def test_navigation_links_report_missing_escape_absolute_and_file_uri(tmp_path: Path) -> None:
    (tmp_path / "index.md").write_text(
        "[gone](missing.md) [escape](../outside.md) [absolute](/tmp/file) "
        "[local](file:///tmp/file)\n"
    )
    errors: list[str] = []

    check_navigation_links(tmp_path, ("index.md", "not-here.md"), errors)

    assert len(errors) == 5
    assert any("missing.md" in error for error in errors)
    assert any("outside.md" in error for error in errors)
    assert any("/tmp/file" in error and "non-portable" in error for error in errors)
    assert any("file:///tmp/file" in error and "non-portable" in error for error in errors)
    assert any("navigation page is missing" in error for error in errors)


def test_navigation_links_report_malformed_url(tmp_path: Path) -> None:
    (tmp_path / "index.md").write_text("[bad](https://[)\n")
    errors: list[str] = []

    check_navigation_links(tmp_path, ("index.md",), errors)

    assert len(errors) == 1
    assert "malformed link" in errors[0]
