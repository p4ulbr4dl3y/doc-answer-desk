"""The export must teach the shape the answerer serves, and it must refuse to teach the other one.

v4 cost four hours of a free T4 and a night of supervision to learn a lesson that was already
written down: the served prompt asks for `{"answer": ..., "refusal": ...}`, the export ran without
`--json-target`, the targets were prose, and the adapter answered in prose - 0/109 structured
verdicts on the test split, while `meta.target_json: false` sat in every row saying so.
"""

from __future__ import annotations

import importlib.util
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
# `lfm3_export.py` imports its sibling `lfm3_compact`; loading it by path does not add `labs/`.
sys.path.insert(0, str(ROOT / "labs"))


def export_module():
    spec = importlib.util.spec_from_file_location("lfm3_export", ROOT / "labs" / "lfm3_export.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SERVED_MARK = 'Формат ответа: один JSON-объект без markdown: {"answer": "...", "refusal": <bool>}'


def test_the_served_prompt_is_recognised() -> None:
    assert export_module().want_json_verdict(SERVED_MARK) is True


def test_a_plain_prompt_is_not() -> None:
    module = export_module()
    assert module.want_json_verdict("Ответь коротко, со ссылками [id].") is False
    # JSON named without the refusal field is not the served shape.
    assert module.want_json_verdict('Верни JSON: {"text": "..."}') is False


def test_export_refuses_prose_targets_for_the_served_prompt(tmp_path: pathlib.Path) -> None:
    import json
    import subprocess

    row = {
        "id": "x",
        "messages": [
            {"role": "system", "content": SERVED_MARK},
            {"role": "user", "content": "Вопрос: сколько?\n\n[id] фрагмент 5"},
        ],
        "target": {"text": "пять [id]", "refused": False, "citations": ["id"]},
        "reference": "пять",
        "meta": {"id": "x", "variant": "positive", "split": "train", "usable": True},
    }
    dataset = tmp_path / "rows.jsonl"
    dataset.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "labs" / "lfm3_export.py"),
            "--dataset",
            str(dataset),
            "--out",
            str(tmp_path / "out"),
            "--keep-unverified",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "--json-target" in result.stderr + result.stdout
