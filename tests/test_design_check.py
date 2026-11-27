"""The design gate has to fail on a bad component and pass on the tree it guards."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _module():
    spec = importlib.util.spec_from_file_location(
        "design_check", ROOT / "scripts" / "design_check.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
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
    assert _lines(tmp_path, '<div className="rounded-full" /> // design-allow: R8 ADR-0064') == []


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
        "// design-allow: R8 ADR-0064\n"
        "/>\n"
        '<span className="text-on-dark bg-scrim" />\n'
    )
    assert _lines(tmp_path, markup) == []


def _codes(tmp_path: Path, markup: str, name: str = "probe.tsx") -> set[str]:
    return {error.split(": ")[1] for error in _lines(tmp_path, markup, name=name)}


def test_r1_display_has_one_home(tmp_path: Path) -> None:
    assert "R1" in _codes(tmp_path, '<h1 className="text-display" />')
    assert "R1" in _codes(tmp_path, '<h1 className="text-hero" />')
    assert _codes(tmp_path, '<h1 className="text-heading" />') == set()
    screen = tmp_path / "NewChatScreen.tsx"
    screen.write_text('<h1 className="text-display" />', encoding="utf-8")
    errors: list[str] = []
    _module().check_file(screen, errors)
    assert errors == []


def test_r2_shadow_names_its_object(tmp_path: Path) -> None:
    assert "R2" in _codes(tmp_path, '<div className="shadow-sm" />')
    assert "R2" in _codes(tmp_path, '<div className="shadow-ink" />')
    assert _codes(tmp_path, '<div className="shadow-sheet" />') == set()
    assert _codes(tmp_path, '<div className="shadow-pop" />') == set()


def test_r3_arbitrary_values_need_a_real_length(tmp_path: Path) -> None:
    assert "R3" in _codes(tmp_path, '<div className="tracking-[0.14em]" />')
    assert "R3" in _codes(tmp_path, '<div className="w-[320px]" />')
    assert _codes(tmp_path, '<div className="w-[calc(100%-2rem)]" />') == set()
    assert _codes(tmp_path, '<div className="h-[var(--row)]" />') == set()


def test_r4_hover_is_guarded(tmp_path: Path) -> None:
    assert "R4" in _codes(tmp_path, '<div className="hover:bg-rule" />')
    assert "R4" in _codes(tmp_path, '<div className="group-hover:flex" />')
    assert _codes(tmp_path, '<div className="can-hover:bg-rule" />') == set()
    assert _codes(tmp_path, '<div className="hoverable:group-hover:flex" />') == set()


def test_r5_hover_steps_towards_the_ink(tmp_path: Path) -> None:
    assert "R5" in _codes(tmp_path, '<div className="can-hover:bg-paper" />')
    assert "R5" in _codes(tmp_path, '<div className="focus-visible:bg-paper" />')
    assert _codes(tmp_path, '<div className="can-hover:bg-rule/60" />') == set()


def test_r6_outline_none_keeps_a_focus_ring(tmp_path: Path) -> None:
    assert "R6" in _codes(tmp_path, '<button className="outline-none" />')
    assert "R6" in _codes(tmp_path, '<input className="focus:outline-none" />')
    assert _codes(tmp_path, '<button className="focus-visible:outline-ink" />') == set()


def test_r7_min_h_is_the_touch_scale(tmp_path: Path) -> None:
    assert "R7" in _codes(tmp_path, '<div className="min-h-10" />')
    assert "R7" in _codes(tmp_path, '<div className="min-h-12" />')
    assert "R7" in _codes(tmp_path, '<div className="h-10" />')
    assert _codes(tmp_path, '<div className="min-h-11 md:min-h-9" />') == set()
    assert _codes(tmp_path, '<div className="min-h-[calc(100dvh-12rem)]" />') == set()


def test_r8_round_is_for_dots_and_bars(tmp_path: Path) -> None:
    assert "R8" in _codes(tmp_path, '<div className="rounded-full" />')
    assert _codes(tmp_path, '<span className="size-1.5 rounded-full" />') == set()
    assert _codes(tmp_path, '<div className="h-1 rounded-full" />') == set()


def test_r9_one_hairline(tmp_path: Path) -> None:
    assert "R9" in _codes(tmp_path, '<div className="border-2 border-rule" />')
    assert "R9" in _codes(tmp_path, '<div className="border-l-2 px-2" />')
    assert _codes(tmp_path, '<div className="border-l-2 border-marker" />') == set()
    assert _codes(tmp_path, '<div className="border border-rule" />') == set()


def test_r10_extended_colour_variants(tmp_path: Path) -> None:
    assert "R10" in _codes(tmp_path, '<div className="ring-red-500" />')
    assert "R10" in _codes(tmp_path, '<div className="divide-slate-200" />')
    assert "R10" in _codes(tmp_path, '<div className="from-amber-50" />')
    assert _codes(tmp_path, '<div className="ring-ink/40" />') == set()


def test_r11_bare_round_is_not_a_class(tmp_path: Path) -> None:
    assert "R11" in _codes(tmp_path, '<div className="rounded" />')
    assert _codes(tmp_path, '<div className="rounded-control" />') == set()
    assert _codes(tmp_path, "const rounded = Math.round(value)") == set()


def test_r12_leading_and_tracking_are_named(tmp_path: Path) -> None:
    assert "R12" in _codes(tmp_path, '<p className="leading-7" />')
    assert "R12" in _codes(tmp_path, '<p className="text-read leading-5" />')
    assert "R12" in _codes(tmp_path, '<h2 className="tracking-tight" />')
    assert _codes(tmp_path, '<p className="leading-5" />') == set()
    assert _codes(tmp_path, '<p className="text-read" />') == set()


def test_r13_truncation_carries_its_title(tmp_path: Path) -> None:
    assert "R13" in _codes(tmp_path, '<span className="truncate">x</span>')
    assert "R13" in _codes(tmp_path, '<span className="line-clamp-2">x</span>')
    assert _codes(tmp_path, '<span className="truncate" title="x">x</span>') == set()


def test_r14_progressbar_and_container_autofocus(tmp_path: Path) -> None:
    assert "R14" in _codes(tmp_path, '<div role="progressbar" />')
    assert _codes(tmp_path, '<div role="progressbar" aria-label="Ход" />') == set()
    assert "R14" in _codes(tmp_path, "<div autoFocus />")
    assert _codes(tmp_path, "<input autoFocus />") == set()


def test_r15_letter_keys_use_the_physical_code(tmp_path: Path) -> None:
    assert "R15" in _codes(tmp_path, "if (event.key === 'j') move()")
    assert "R15" in _codes(tmp_path, "if (event.key.toLowerCase() === 'k') open()")
    assert _codes(tmp_path, "if (event.code === 'KeyJ') move()") == set()
    assert _codes(tmp_path, "if (event.key === 'Escape') close()") == set()


def test_r16_a_screen_has_a_heading(tmp_path: Path) -> None:
    assert "R16" in _codes(tmp_path, "<div />", name="ProbeScreen.tsx")
    assert _codes(tmp_path, "<h1>Экран</h1>", name="ProbeScreen.tsx") == set()
    assert _codes(tmp_path, '<PageHeader title="Экран" />', name="ProbeScreen.tsx") == set()
    verdict = '<EmptyState title="Нет доступа" titleAs="h1" />'
    assert _codes(tmp_path, verdict, name="ProbeScreen.tsx") == set()


def test_r17_smooth_scroll_asks_first(tmp_path: Path) -> None:
    assert "R17" in _codes(tmp_path, "el.scrollIntoView({ behavior: 'smooth' })")
    assert _codes(tmp_path, "el.scrollIntoView({ behavior: scrollBehavior() })") == set()


def test_r18_russian_plural_uses_plural(tmp_path: Path) -> None:
    assert "R18" in _codes(tmp_path, "n === 1 ? 'страница' : 'страниц'")
    assert _codes(tmp_path, "plural(n, 'страница', 'страницы', 'страниц')") == set()


def test_r19_a_card_is_the_component(tmp_path: Path) -> None:
    assert "R19" in _codes(
        tmp_path, '<div className="rounded-panel border border-rule bg-sheet" />'
    )
    assert _codes(tmp_path, '<Card className="p-6" />') == set()


def test_r20_uppercase_mono_is_the_label(tmp_path: Path) -> None:
    errors = _lines(
        tmp_path, '<p className="font-mono text-caption uppercase tracking-[0.14em]" />'
    )
    assert any("R20" in error for error in errors)
    assert _codes(tmp_path, '<p className="rule-label" />') == set()


def test_r21_memory_size_is_a_constant(tmp_path: Path) -> None:
    assert "R21" in _codes(tmp_path, "<p>64 МБ</p>")
    assert _codes(tmp_path, "<p>{MAX_UPLOAD_LABEL}</p>") == set()


def test_an_allow_mark_needs_an_adr(tmp_path: Path) -> None:
    errors = _lines(tmp_path, '<div className="rounded-full" /> // design-allow: R8')
    assert any("must name an ADR" in error for error in errors)
    assert _lines(tmp_path, '<div className="rounded-full" /> // design-allow: R8 ADR-0064') == []


def test_plain_ts_and_css_are_scanned(tmp_path: Path) -> None:
    assert "radius" in _codes(tmp_path, 'export const ROW = "rounded-lg"', name="probe.ts")
    assert "R10" in _codes(tmp_path, "@layer base {\n  .x { color: #fff; }\n}\n", name="probe.css")


def test_sources_skip_types_and_build_output() -> None:
    paths = _module().sources()
    names = {path.name for path in paths}
    assert "button.ts" in names
    assert "styles.css" in names
    assert "schema.d.ts" not in names
    assert not any("node_modules" in path.parts for path in paths)
    assert not any("dist" in path.parts for path in paths)
