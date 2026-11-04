"""The design gate has to fail on a bad component and pass on the tree it guards."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _module():
    spec = importlib.util.spec_from_file_location(
        "design_check", ROOT / "scripts" / "design_check.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _lines(tmp_path: Path, markup: str, name: str = "probe.tsx") -> list[str]:
    probe = tmp_path / name
    probe.write_text(markup, encoding="utf-8")
    errors: list[str] = []
    _module().check_file(probe, errors)
    return errors


def test_the_repository_passes_its_own_gate() -> None:
    errors: list[str] = []
    module = _module()
    for path in module.sources():
        module.check_file(path, errors)
    assert errors == []


def test_a_rounded_corner_fails(tmp_path: Path) -> None:
    assert _lines(tmp_path, '<div className="rounded-lg" />')


def test_rounded_full_needs_the_dot_exception(tmp_path: Path) -> None:
    assert _lines(tmp_path, '<div className="rounded-full" />')
    assert _lines(tmp_path, '<div className="rounded-full" /> // design-allow: radius') == []


def test_a_raw_colour_fails(tmp_path: Path) -> None:
    assert _lines(tmp_path, '<p className="text-white" />')
    assert _lines(tmp_path, '<p style={{ color: "#ff00aa" }} />')
    assert _lines(tmp_path, '<p className="bg-red-500" />')


def test_a_size_outside_the_scale_fails(tmp_path: Path) -> None:
    assert _lines(tmp_path, '<p className="text-sm" />')
    assert _lines(tmp_path, '<p className="text-[15px]" />')


def test_a_second_weight_fails(tmp_path: Path) -> None:
    assert _lines(tmp_path, '<p className="font-semibold" />')


def test_a_dark_variant_fails_but_a_record_key_does_not(tmp_path: Path) -> None:
    assert _lines(tmp_path, '<p className="bg-paper dark:bg-ink" />')
    assert _lines(tmp_path, "const labels = { dark: 'Тёмная' }") == []


def test_default_and_arbitrary_shadows_fail(tmp_path: Path) -> None:
    assert _lines(tmp_path, '<p className="shadow-[0_2px_0_red]" />')
    assert _lines(tmp_path, '<p className="shadow-sm" />')
    assert _lines(tmp_path, '<p className="shadow-sheet" />') == []


def test_glass_and_gradients_fail(tmp_path: Path) -> None:
    assert _lines(tmp_path, '<header className="bg-paper/95 backdrop-blur" />')
    assert _lines(tmp_path, '<div className="bg-gradient-to-r from-paper" />')


def test_hover_must_be_guarded(tmp_path: Path) -> None:
    assert _lines(tmp_path, '<div className="hover:bg-rule" />')
    assert _lines(tmp_path, '<div className="group-hover:flex" />')
    assert _lines(tmp_path, '<div className="can-hover:hover:bg-rule" />')
    assert _lines(tmp_path, '<div className="can-hover:bg-rule" />') == []
    assert _lines(tmp_path, '<div className="hoverable:group-hover:flex" />') == []


def test_a_local_focus_ring_fails(tmp_path: Path) -> None:
    assert _lines(tmp_path, '<div className="focus-visible:ring-2 focus-visible:ring-ink/40" />')


def test_unconditional_smooth_scroll_fails(tmp_path: Path) -> None:
    assert _lines(tmp_path, "el.scrollIntoView({ behavior: 'smooth' })")
    assert _lines(tmp_path, "el.scrollIntoView({ behavior: scrollBehavior() })") == []


def test_a_native_control_fails(tmp_path: Path) -> None:
    """`accent-*` leaves the box to the platform: rounded on one OS, filled on another."""
    assert _lines(tmp_path, '<input type="checkbox" className="size-5 accent-ink" />')


def test_comments_are_not_evidence(tmp_path: Path) -> None:
    markup = (
        "/* a note about hover:bg-rule and rounded-lg */\n"
        "// another about text-sm and shadow-sm\n"
        '<p className="text-read" />\n'
    )
    assert _lines(tmp_path, markup) == []


def test_css_hover_must_live_in_a_hover_media(tmp_path: Path) -> None:
    bare = "@layer components {\n  .row:hover { color: var(--color-ink); }\n}\n"
    assert _lines(tmp_path, bare, name="probe.css")

    guarded = (
        "@layer components {\n"
        "  @media (hover: hover) and (pointer: fine) {\n"
        "    .row:hover { color: var(--color-ink); }\n"
        "  }\n"
        "}\n"
    )
    assert _lines(tmp_path, guarded, name="probe.css") == []


def test_css_outside_the_component_layer_is_not_scanned(tmp_path: Path) -> None:
    """`@theme` owns the palette: its hex values are the tokens components must use."""
    theme = "@theme {\n  --color-paper: #e9eae3;\n}\n"
    assert _lines(tmp_path, theme, name="probe.css") == []


def test_css_print_keeps_its_own_ink(tmp_path: Path) -> None:
    printed = (
        "@layer components {\n"
        "  @media print {\n"
        "    body { background: #fff; color: #000; }\n"
        "  }\n"
        "}\n"
    )
    assert _lines(tmp_path, printed, name="probe.css") == []


def test_the_system_itself_passes(tmp_path: Path) -> None:
    markup = (
        '<div className="rounded-control border border-rule bg-sheet text-body font-medium" />\n'
        '<p className="rounded-t-panel rounded-full text-read text-ink shadow-sheet" '
        "// design-allow: radius\n"
        "/>\n"
        '<span className="text-on-dark bg-scrim" />\n'
    )
    assert _lines(tmp_path, markup) == []
