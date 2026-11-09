"""Mutation tests for the web's semantic boundary, using tiny production trees."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "web_boundary_check", ROOT / "scripts/web_boundary_check.py"
)
assert spec
assert spec.loader
boundary = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = boundary
spec.loader.exec_module(boundary)


def tree(root: Path, files: dict[str, str]) -> list[str]:
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return boundary.check(root)


def codes(errors: list[str]) -> set[str]:
    return {error.split(": ")[1] for error in errors}


def test_repository_is_clean() -> None:
    assert boundary.check(boundary.SOURCE) == []


def test_wb01_marker_regex_and_regexp(tmp_path: Path) -> None:
    base = {"routes/app.ts": "import '@/lib/a'", "lib/a.ts": "const x = /chunk[_ -]?id/"}
    assert "WB01" in codes(tree(tmp_path, base))
    base["lib/a.ts"] = r"const x = /\[([^\]\s]+)\]/"
    assert "WB01" in codes(tree(tmp_path, base))
    base["lib/a.ts"] = "const x = new RegExp('chunk_id')"
    assert "WB01" in codes(tree(tmp_path, base))
    base["lib/a.ts"] = "const marker = '[chunk_id]'"
    assert "WB01" in codes(tree(tmp_path, base))
    base["lib/a.ts"] = "const field = 'chunk_id' // API property, not parsing"
    assert "WB01" not in codes(tree(tmp_path, base))


def test_wb02_markers_comments_and_exception(tmp_path: Path) -> None:
    name = "routes/app.ts"
    assert "WB02" in codes(tree(tmp_path, {name: "const x = /обрезано/"}))
    assert "WB02" in codes(tree(tmp_path, {name: "const x = <span>обрезано</span>"}))
    assert "WB02" not in codes(tree(tmp_path, {name: "// /обрезано/\nconst x = true"}))
    assert tree(tmp_path, {name: "const x = /обрезано/ // boundary-allow: WB02 ADR-0078"}) == []
    assert "ALLOW" in codes(tree(tmp_path, {name: "const x = 1 // boundary-allow: WB02"}))
    assert "WB02" in codes(
        tree(tmp_path, {name: "const x = /обрезано/ // boundary-allow: WB03 ADR-0078"})
    )
    assert "WB02" in codes(
        tree(tmp_path, {name: "const x = /обрезано/; const s = 'boundary-allow: WB02 ADR-0078'"})
    )


def test_wb03_markup_and_real_jsx_exception(tmp_path: Path) -> None:
    name = "routes/app.tsx"
    assert "WB03" in codes(tree(tmp_path, {name: "const x = '<table><tr><td>'"}))
    assert "WB03" in codes(tree(tmp_path, {name: "const x = <table />"}))
    assert (
        tree(tmp_path, {name: "const x = <>{/* boundary-allow: WB03 ADR-0067 */}<table /></>"})
        == []
    )
    assert tree(tmp_path, {name: "// <table>\nconst x = <div />"}) == []


def test_wb04_uses_symbolic_bound(tmp_path: Path) -> None:
    assert "WB04" in codes(
        tree(tmp_path, {"routes/app.tsx": "const x = <input maxLength={300} />"})
    )
    assert (
        tree(tmp_path, {"routes/app.tsx": "const x = <input maxLength={BOUNDS.maxTitleLength} />"})
        == []
    )


def test_wb05_lib_bound_and_exceptions(tmp_path: Path) -> None:
    files = {"routes/app.ts": "import '@/lib/a'", "lib/a.ts": "const limit = 200"}
    assert "WB05" in codes(tree(tmp_path, files))
    files["lib/a.ts"] = "const pixels = 200 // boundary-allow: WB05 ADR-0067"
    assert tree(tmp_path, files) == []
    files["lib/a.ts"] = "const limit = BOUNDS.maxPageSize // 200"
    assert tree(tmp_path, files) == []


def test_wb06_multiline_and_nested_batch_loops(tmp_path: Path) -> None:
    name = "features/corpus/hooks/useBatch.ts"
    assert "WB06" in codes(
        tree(tmp_path, {name: "for (const id of ids) { if (ok) { await api.remove(id) } }"})
    )
    assert "WB06" in codes(
        tree(tmp_path, {name: "for (const id of ids)\n await mutation.mutateAsync(id);"})
    )
    assert (
        tree(tmp_path, {name: "for (const id of ids) { collect(id) }\nawait api.batch(ids)"}) == []
    )
    assert tree(tmp_path, {name: "// for (const x of ids) { await api.remove(x) }"}) == []


def test_wb07_duplicate_stems(tmp_path: Path) -> None:
    files = {
        "routes/app.ts": "import '@/lib/a'\nimport '@/lib/b'",
        "lib/a.ts": "function stem(x: string) {}",
        "lib/b.ts": "function stem(x: string) {}",
    }
    assert "WB07" in codes(tree(tmp_path, files))
    files["lib/b.ts"] = "import { stem } from './a'"
    assert "WB07" not in codes(tree(tmp_path, files))


def test_wb08_transitive_reexports_and_orphan_cycles(tmp_path: Path) -> None:
    files = {
        "routes/app.ts": "import '@/lib/a'",
        "lib/a.ts": "export * from './b'",
        "lib/b.ts": "export const b = 1",
    }
    assert tree(tmp_path, files) == []
    files["routes/app.ts"] = "const s = \"import '@/lib/a'\""
    files["lib/b.ts"] = "import './a'"
    assert "WB08" in codes(tree(tmp_path, files))
    files["routes/app.ts"] = "import('@/lib/a')"
    assert tree(tmp_path, files) == []


def test_test_only_import_does_not_make_lib_live(tmp_path: Path) -> None:
    assert "WB08" in codes(
        tree(
            tmp_path,
            {"lib/orphan.ts": "export const x = 1", "routes/app.test.ts": "import '@/lib/orphan'"},
        )
    )


def test_empty_lib_and_jsx_comments(tmp_path: Path) -> None:
    assert "WB08" in codes(tree(tmp_path, {"lib/empty.ts": ""}))
    name = "routes/app.tsx"
    assert "WB03" not in codes(
        tree(
            tmp_path, {name: "const x = <>\n{/* boundary-allow: WB03 ADR-0067 */}\n<table />\n</>"}
        )
    )


def test_project_rules_accept_only_their_own_exception(tmp_path: Path) -> None:
    files = {
        "routes/app.ts": "import '@/lib/a'\nimport '@/lib/b'",
        "lib/a.ts": "function stem() {} // boundary-allow: WB07 ADR-0060",
        "lib/b.ts": "function stem() {} // boundary-allow: WB07 ADR-0060",
        "lib/empty.ts": "// boundary-allow: WB08 ADR-0060",
    }
    assert tree(tmp_path, files) == []
    files["lib/a.ts"] = "function stem() {} // boundary-allow: WB08 ADR-0060"
    assert "WB07" in codes(tree(tmp_path, files))
