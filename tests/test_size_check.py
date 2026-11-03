"""The size gate must pass on the tree it guards and fail on a new god file."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _module():
    spec = importlib.util.spec_from_file_location("size_check", ROOT / "scripts" / "size_check.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _source(root: Path, name: str = "big.py") -> Path:
    path = root / "packages" / "demo" / "src" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x = 1\n" * 501, encoding="utf-8")
    return path


def test_the_repository_passes_its_own_gate() -> None:
    assert _module().main([]) == 0


def test_a_new_oversized_file_fails_until_it_is_recorded(tmp_path: Path, monkeypatch) -> None:
    module = _module()
    monkeypatch.setattr(module, "ROOT", tmp_path)
    baseline = tmp_path / "size_baseline.json"
    monkeypatch.setattr(module, "BASELINE", baseline)
    _source(tmp_path)

    assert module.main([]) == 1
    assert module.main(["--write"]) == 0
    assert json.loads(baseline.read_text(encoding="utf-8")) == {"packages/demo/src/big.py": 501}
    assert module.main([]) == 0


def test_growth_over_the_baseline_fails(tmp_path: Path, monkeypatch) -> None:
    module = _module()
    monkeypatch.setattr(module, "ROOT", tmp_path)
    baseline = tmp_path / "size_baseline.json"
    monkeypatch.setattr(module, "BASELINE", baseline)
    path = _source(tmp_path)
    baseline.write_text(json.dumps({"packages/demo/src/big.py": 501}), encoding="utf-8")

    path.write_text("x = 1\n" * 520, encoding="utf-8")

    assert module.main([]) == 1


def test_a_file_that_shrinks_requires_a_baseline_update(tmp_path: Path, monkeypatch) -> None:
    module = _module()
    monkeypatch.setattr(module, "ROOT", tmp_path)
    baseline = tmp_path / "size_baseline.json"
    monkeypatch.setattr(module, "BASELINE", baseline)
    path = _source(tmp_path)
    baseline.write_text(json.dumps({"packages/demo/src/big.py": 510}), encoding="utf-8")

    assert path.exists()
    assert module.main([]) == 1
