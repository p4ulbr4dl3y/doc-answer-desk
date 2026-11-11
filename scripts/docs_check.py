"""Docs gate: contracts reference real ports, tasks have valid frontmatter, index is fresh."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import yaml

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
TASKS = DOCS / "tasks"
CONTRACTS = DOCS / "contracts"

TASK_KEYS = {"id", "owner", "scope", "status", "dod"}
STATUSES = {"planned", "doing", "review", "done", "proposed"}

# Curated entry points only: historical reports may intentionally reference local artefacts.
NAVIGATION = (
    "README.md",
    "docs/README.md",
    "docs/ADR_INDEX.md",
    "docs/EXPERIMENTS_INDEX.md",
    "docs/CONTRACTS_GUIDE.md",
    "docs/OPEN_TASKS.md",
    "docs/experiments/README.md",
    "docs/plans/documentation-and-repository.md",
    "docs/audits/2026-11-10-production-b1-b3.md",
    "docs/PRODUCTION_STACK.md",
    "labs/README.md",
    "labs/INVENTORY.md",
    "scripts/README.md",
    "scripts/INVENTORY.md",
    "configs/README.md",
    "data/README.md",
    "tests/README.md",
)
INLINE_LINK = re.compile(r"(?<!!)\[[^\]\n]+\]\(([^\s)]+)(?:\s+[^)]*)?\)")


def _frontmatter(path: Path) -> dict[str, object]:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        return {}
    _, _, rest = text.partition("---\n")
    block, _, _ = rest.partition("\n---\n")
    meta = yaml.safe_load(block) or {}
    return meta if isinstance(meta, dict) else {}


def check_contracts(errors: list[str]) -> None:
    from ocrrag_core.ports import PORTS

    for path in sorted(CONTRACTS.glob("*.md")):
        markers = re.findall(
            r"^port:\s*(\w+)$", path.read_text(encoding="utf-8"), flags=re.MULTILINE
        )
        if not markers:
            errors.append(f"{path.name}: no 'port: <name>' markers")
        for port in markers:
            if port != "core" and port not in PORTS:
                errors.append(f"{path.name}: unknown port {port!r}")


def check_adrs(errors: list[str]) -> None:
    """ADR numbers are permanent identities: two files with one number are a mess."""
    seen: dict[str, Path] = {}
    for path in sorted((DOCS / "adr").glob("*.md")):
        match = re.match(r"^(\d{4})-([a-z0-9-]+)\.md$", path.name)
        if match is None:
            errors.append(f"docs/adr/{path.name}: expected NNNN-slug.md")
            continue
        number = match.group(1)
        heading = re.search(r"(?m)^#\s+ADR-(\d{4})\b", path.read_text(encoding="utf-8"))
        if heading is None:
            errors.append(f"docs/adr/{path.name}: no '# ADR-{number}:' heading")
        elif heading.group(1) != number:
            errors.append(
                f"docs/adr/{path.name}: heading says ADR-{heading.group(1)}, file says {number}"
            )
        if number in seen:
            errors.append(f"docs/adr/{path.name}: ADR-{number} already used by {seen[number].name}")
        seen[number] = path

    for path in sorted(DOCS.rglob("*.md")):
        text = path.read_text(encoding="utf-8")
        for referenced in re.findall(r"docs/adr/(\d{4}-[a-z0-9-]+\.md)", text):
            if not (DOCS / "adr" / referenced).exists():
                errors.append(f"{path.relative_to(ROOT)}: references missing docs/adr/{referenced}")
        for match in re.finditer(r"(?m)^\s*(?:[-*]\s*)?(?:<!--\s*)?(TODO|FIXME)\b", text):
            line = text.count("\n", 0, match.start()) + 1
            errors.append(f"{path.relative_to(ROOT)}:{line}: {match.group(1)} without a task")


def check_navigation_links(root: Path, pages: tuple[str, ...], errors: list[str]) -> None:
    """Check relative inline links on curated entry pages, not external URLs or anchors."""
    root = root.resolve()
    for name in pages:
        page = root / name
        if not page.is_file():
            errors.append(f"{name}: navigation page is missing")
            continue
        for match in INLINE_LINK.finditer(page.read_text(encoding="utf-8")):
            link = match.group(1)
            try:
                url = urlsplit(link)
            except ValueError:
                errors.append(f"{name}: malformed link {link!r}")
                continue
            if url.scheme in {"https", "http", "mailto"}:
                continue
            if url.scheme or url.netloc or url.path.startswith("/"):
                errors.append(f"{name}: non-portable link {link!r}")
                continue
            if not url.path:
                continue  # Fragment on this page; headings are not checked.
            target = (page.parent / unquote(url.path)).resolve()
            if not target.is_relative_to(root) or not target.exists():
                errors.append(f"{name}: missing or outside-repo link {link!r}")


def check_tasks(errors: list[str]) -> list[dict[str, object]]:
    tasks: list[dict[str, object]] = []
    for path in sorted(TASKS.glob("*.md")):
        if path.name == "README.md":
            continue
        meta = _frontmatter(path)
        if meta.get("id") != path.stem:
            errors.append(f"{path.name}: id {meta.get('id')!r} must match the file name")
        missing = TASK_KEYS - set(meta)
        if missing:
            errors.append(f"{path.name}: missing frontmatter keys {sorted(missing)}")
        if meta.get("status") not in STATUSES:
            errors.append(f"{path.name}: bad status {meta.get('status')!r}")
        dod = meta.get("dod")
        if not isinstance(dod, list) or not dod:
            errors.append(f"{path.name}: dod must be a non-empty list")
        tasks.append({"file": path.name, **meta})
    return tasks


def render_index(tasks: list[dict[str, object]]) -> str:
    lines = [
        "# Tasks",
        "",
        "Generated by `make docs-index`. Do not edit by hand.",
        "",
        "| id | owner | status | scope |",
        "|---|---|---|---|",
    ]
    for task in sorted(tasks, key=lambda item: str(item.get("id"))):
        scope = task.get("scope") or []
        cells = "<br>".join(f"`{item}`" for item in scope) if isinstance(scope, list) else ""
        lines.append(f"| {task.get('id')} | {task.get('owner')} | {task.get('status')} | {cells} |")
    lines.append("")
    return "\n".join(lines)


def check_index_coverage(
    root: Path, index_name: str, source_dir: str, excluded: set[str], errors: list[str]
) -> None:
    """Require a link to each Markdown file in a curated historical index."""
    root = root.resolve()
    index = root / index_name
    if not index.is_file():
        errors.append(f"{index_name}: index is missing")
        return
    linked: set[Path] = set()
    for match in INLINE_LINK.finditer(index.read_text(encoding="utf-8")):
        try:
            url = urlsplit(match.group(1))
        except ValueError:
            continue  # Navigation check reports malformed URLs.
        if not url.scheme and not url.netloc and url.path and not url.path.startswith("/"):
            linked.add((index.parent / unquote(url.path)).resolve())
    source = root / source_dir
    if not source.is_dir():
        errors.append(f"{index_name}: source directory {source_dir} is missing")
        return
    for path in sorted(source.glob("*.md")):
        if path.name not in excluded and path.resolve() not in linked:
            errors.append(f"{index_name}: missing entry for {path.relative_to(root)}")


def render_open_tasks(tasks: list[dict[str, object]]) -> str:
    """Render unresolved task metadata, without claiming that it is up to date."""
    lines = [
        "# Незакрытые карточки задач",
        "",
        "Сгенерировано `make docs-index` из frontmatter карточек. Не редактировать вручную.",
        "Статус и owner отражают только запись в карточке: они могут устареть и не доказывают",
        "текущую активность, приоритет или готовность. Сверяйте с планом и результатами проверок.",
        "Полный технический реестр со scope — [tasks/README.md](tasks/README.md).",
        "",
    ]
    for status in ("doing", "review", "planned", "proposed"):
        selected = sorted(
            (task for task in tasks if task.get("status") == status),
            key=lambda task: str(task.get("id")),
        )
        lines.extend((f"## {status} ({len(selected)})", ""))
        if not selected:
            lines.extend(("Нет карточек.", ""))
            continue
        lines.extend(("| Задача | Owner в карточке |", "|---|---|"))
        for task in selected:
            task_id = str(task.get("id"))
            title = task_id.replace("|", "\\|").replace("[", "\\[").replace("]", "\\]")
            owner = str(task.get("owner", "")).replace("|", "\\|").replace("\n", " ")
            filename = quote(task_id + ".md", safe="")
            lines.append(f"| [{title}](tasks/{filename}) | {owner} |")
        lines.append("")
    return "\n".join(lines)


def check_generated_file(
    path: Path, name: str, expected: str, *, write: bool, errors: list[str]
) -> None:
    if write:
        path.write_text(expected, encoding="utf-8")
    elif not path.is_file() or path.read_text(encoding="utf-8") != expected:
        errors.append(f"{name} is stale: run `make docs-index`")


def main(argv: list[str]) -> int:
    errors: list[str] = []
    check_contracts(errors)
    check_adrs(errors)
    tasks = check_tasks(errors)
    write = "--write-index" in argv
    for path, content in (
        (TASKS / "README.md", render_index(tasks)),
        (DOCS / "OPEN_TASKS.md", render_open_tasks(tasks)),
    ):
        check_generated_file(path, str(path.relative_to(ROOT)), content, write=write, errors=errors)
    check_navigation_links(ROOT, NAVIGATION, errors)
    check_index_coverage(ROOT, "docs/ADR_INDEX.md", "docs/adr", set(), errors)
    check_index_coverage(
        ROOT, "docs/EXPERIMENTS_INDEX.md", "docs/experiments", {"README.md"}, errors
    )

    for error in errors:
        print(f"docs-check: {error}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
