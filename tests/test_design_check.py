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


def _lines(tmp_path: Path, markup: str) -> list[str]:
    probe = tmp_path / "probe.tsx"
    probe.write_text(markup, encoding="utf-8")
    errors: list[str] = []
    _module().check_file(probe, errors)
    return errors


def test_the_repository_passes_its_own_gate() -> None:
    errors: list[str] = []
    module = _module()
    for path in sorted((ROOT / "apps" / "web" / "src").rglob("*.tsx")):
        module.check_file(path, errors)
    assert errors == []


def test_a_rounded_corner_fails(tmp_path: Path) -> None:
    assert _lines(tmp_path, '<div className="rounded-lg" />')


def test_a_raw_colour_fails(tmp_path: Path) -> None:
    assert _lines(tmp_path, '<p className="text-white" />')
    assert _lines(tmp_path, '<p style={{ color: "#ff00aa" }} />')


def test_a_size_outside_the_scale_fails(tmp_path: Path) -> None:
    assert _lines(tmp_path, '<p className="text-sm" />')
    assert _lines(tmp_path, '<p className="text-[15px]" />')


def test_a_second_weight_fails(tmp_path: Path) -> None:
    assert _lines(tmp_path, '<p className="font-semibold" />')


def test_a_dark_variant_fails(tmp_path: Path) -> None:
    assert _lines(tmp_path, '<p className="bg-paper dark:bg-ink" />')


def test_an_arbitrary_shadow_fails(tmp_path: Path) -> None:
    assert _lines(tmp_path, '<p className="shadow-[0_2px_0_red]" />')


def test_a_native_control_fails(tmp_path: Path) -> None:
    """`accent-*` leaves the box to the platform: rounded on one OS, filled on another."""
    assert _lines(tmp_path, '<input type="checkbox" className="size-5 accent-ink" />')


def test_the_system_itself_passes(tmp_path: Path) -> None:
    markup = (
        '<div className="rounded-control border border-rule bg-sheet text-body font-medium" />\n'
        '<p className="rounded-t-panel rounded-full text-read text-ink shadow-sheet" />\n'
        '<span className="text-on-dark bg-scrim" />\n'
    )
    assert _lines(tmp_path, markup) == []
