"""Checkpoint/resume for the kuznitsa harness: a lost tunnel must not lose a run.

The harness talks to a Colab tunnel that drops on its own schedule. Each finished scenario is
appended to a JSONL checkpoint; `--resume` must rebuild the same aggregates without asking the
model again. These tests pin the two things that go wrong silently: records not surviving a
round-trip, and a fresh run reusing a stale file.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def load_harness():
    """Import `eval_kuznitsa.py` without executing `main()`."""
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location("eval_kuznitsa", SCRIPTS / "eval_kuznitsa.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["eval_kuznitsa"] = module
    spec.loader.exec_module(module)
    return module


def test_checkpoint_round_trip_keeps_every_kind(tmp_path: Path) -> None:
    harness = load_harness()
    path = tmp_path / "run.json.progress.jsonl"
    first = harness._Checkpoint(path, resume=False)
    first.put("kuznitsa_v2", "direct", "dir-tech-01", {"ok": True, "doc_hit": True})
    first.put("kuznitsa_v2", "clarify", "clar-01", {"t1_clarify": True, "t2_ok": False})
    first.put("kuznitsa_v2", "oot", "esc-01", {"decision": "escalate", "refused": True})
    first.put("kuznitsa_v2", "hitl", "hitl-01", {"before_answered": False, "after_ok": True})
    first.put("kuznitsa_v2", "sft", "export", {"lines": 6})

    resumed = harness._Checkpoint(path, resume=True)

    assert resumed.get("kuznitsa_v2", "direct", "dir-tech-01") == {
        "variant": "kuznitsa_v2",
        "kind": "direct",
        "id": "dir-tech-01",
        "ok": True,
        "doc_hit": True,
    }
    assert resumed.get("kuznitsa_v2", "clarify", "clar-01")["t2_ok"] is False
    assert resumed.get("kuznitsa_v2", "oot", "esc-01")["decision"] == "escalate"
    # Stateful phases must be re-executed against the fresh application on resume.
    assert resumed.get("kuznitsa_v2", "sft", "export") is None
    assert resumed.get("kuznitsa_v2", "hitl", "hitl-01") is None
    assert '"kind": "hitl"' not in path.read_text(encoding="utf-8")
    assert '"kind": "sft"' not in path.read_text(encoding="utf-8")
    # Unknown scenarios stay unknown, so they are asked again.
    assert resumed.get("kuznitsa_v2", "direct", "dir-tech-02") is None


def test_followup_requires_an_answer_not_just_matching_words_and_citation() -> None:
    harness = load_harness()
    item = {"expected_doc_id": "doc", "must_contain_any": ["координатор"]}
    answer = {
        "decision": "answer",
        "refused": False,
        "text": "Координатор назначает РП.",
        "citations": [{"document_id": "doc"}],
    }
    assert harness._followup_correct(answer, item)
    assert not harness._followup_correct({**answer, "decision": "clarify"}, item)
    assert not harness._followup_correct({**answer, "refused": True}, item)
    assert not harness._followup_correct({**answer, "citations": []}, item)
    assert not harness._followup_correct({**answer, "text": "Неизвестно"}, item)


def test_a_fresh_run_starts_from_an_empty_checkpoint(tmp_path: Path) -> None:
    harness = load_harness()
    path = tmp_path / "run.json.progress.jsonl"
    path.write_text('{"variant": "v", "kind": "direct", "id": "x", "ok": true}\n"junk"\n')

    fresh = harness._Checkpoint(path, resume=False)

    assert fresh.records == {}
    fresh.put("v", "direct", "y", {"ok": False})
    # The stale file was replaced, not appended to.
    assert path.read_text(encoding="utf-8").strip().count("\n") == 0
    assert '"id": "y"' in path.read_text(encoding="utf-8")


def test_a_swapped_rule_fails_the_content_check_though_it_names_the_role() -> None:
    """«АМ» is the expected word, and the swapped answer contains it: only `must_not_match`
    tells «Менеджер по поставке, при его отсутствии АМ» from the answer with the roles
    the other way round."""
    harness = load_harness()
    item = {
        "must_contain_any": ["ам", "менеджер по поставке"],
        "must_not_match": [r"при\s+(?:его|её|ее)\s+отсутствии\W+менеджер\w*\s+по\s+поставк"],
    }
    swapped = "За планирование поставок отвечает АМ, при его отсутствии — Менеджер по поставке."
    faithful = "За планирование поставок отвечает Менеджер по поставке, при его отсутствии — АМ."
    assert not harness._content_ok(swapped, item)
    assert harness._content_ok(faithful, item)
