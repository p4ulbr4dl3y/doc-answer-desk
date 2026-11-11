"""Generated task overview and historical-index coverage."""

from pathlib import Path

from scripts.docs_check import check_generated_file, check_index_coverage, render_open_tasks


def test_open_tasks_group_sort_and_omit_done() -> None:
    tasks: list[dict[str, object]] = [
        {"id": "zeta", "owner": "agent", "status": "doing"},
        {"id": "alpha", "owner": "team", "status": "doing"},
        {"id": "ready", "owner": "x", "status": "review"},
        {"id": "finished", "owner": "x", "status": "done"},
    ]

    result = render_open_tasks(tasks)

    assert "## doing (2)" in result
    assert "## review (1)" in result
    assert "## planned (0)" in result
    assert result.index("[alpha](tasks/alpha.md)") < result.index("[zeta](tasks/zeta.md)")
    assert "[ready](tasks/ready.md)" in result
    assert "finished" not in result
    assert "могут устареть" in result


def test_generated_file_detects_drift_and_can_regenerate(tmp_path: Path) -> None:
    path = tmp_path / "index.md"
    errors: list[str] = []
    check_generated_file(path, "index.md", "new\n", write=False, errors=errors)
    assert errors == ["index.md is stale: run `make docs-index`"]

    errors.clear()
    check_generated_file(path, "index.md", "new\n", write=True, errors=errors)
    check_generated_file(path, "index.md", "new\n", write=False, errors=errors)
    assert errors == []
    path.write_text("old\n")
    check_generated_file(path, "index.md", "new\n", write=False, errors=errors)
    assert errors == ["index.md is stale: run `make docs-index`"]


def test_index_coverage_requires_every_nonexcluded_markdown_entry(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    source = docs / "experiments"
    source.mkdir(parents=True)
    (source / "README.md").write_text("instructions")
    (source / "a.md").write_text("a")
    (source / "b.md").write_text("b")
    (docs / "index.md").write_text("[a](experiments/a.md#details)")
    errors: list[str] = []

    check_index_coverage(tmp_path, "docs/index.md", "docs/experiments", {"README.md"}, errors)

    assert errors == ["docs/index.md: missing entry for docs/experiments/b.md"]
    (docs / "index.md").write_text("[a](experiments/a.md) [b](experiments/b.md)")
    errors.clear()
    check_index_coverage(tmp_path, "docs/index.md", "docs/experiments", {"README.md"}, errors)
    assert errors == []


def test_index_coverage_fails_when_index_or_source_missing(tmp_path: Path) -> None:
    errors: list[str] = []
    check_index_coverage(tmp_path, "index.md", "adr", set(), errors)
    assert errors == ["index.md: index is missing"]

    (tmp_path / "index.md").write_text("# index\n")
    errors.clear()
    check_index_coverage(tmp_path, "index.md", "adr", set(), errors)
    assert errors == ["index.md: source directory adr is missing"]
