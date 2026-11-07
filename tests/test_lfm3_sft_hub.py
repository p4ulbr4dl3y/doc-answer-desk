"""What reaches the hub when a checkpoint lands.

The checkpoints are the run's only survival across a Colab reclaim, and the loss curve is the
only way to read the run while no session exists. On 5 November a refactor left `path` out of
the upload thread's signature: the first push raised `NameError: name 'path' is not defined`
in the background thread, training carried on, and nothing reached the hub until somebody read
the log. This test pins both halves of the upload.

    uv run pytest tests/test_lfm3_sft_hub.py
"""

from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "labs"))

from lfm3_sft import hub_pusher


class FakeApi:
    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    def create_repo(self, repo: str, repo_type: str, exist_ok: bool, private: bool) -> None:
        self.calls.append(("repo", repo, repo_type, str(private)))

    def upload_folder(
        self, folder_path: str, repo_id: str, path_in_repo: str, commit_message: str
    ) -> None:
        self.calls.append(("folder", path_in_repo, commit_message))

    def upload_file(
        self, path_or_fileobj: str, path_in_repo: str, repo_id: str, commit_message: str
    ) -> None:
        self.calls.append(("file", path_in_repo))


def pusher(monkeypatch, out: pathlib.Path):
    import huggingface_hub

    fake = FakeApi()
    monkeypatch.setattr(huggingface_hub, "HfApi", lambda: fake)
    push, join = hub_pusher("someone/repo", out)
    return push, join, fake


def test_checkpoint_and_logs_go_up_together(tmp_path, monkeypatch) -> None:
    (tmp_path / "metrics.jsonl").write_text('{"step": 10}\n')
    (tmp_path / "samples.jsonl").write_text("")
    checkpoint = tmp_path / "checkpoint-10"
    checkpoint.mkdir()
    (checkpoint / "adapter_model.safetensors").write_text("weights")

    push, join, fake = pusher(monkeypatch, tmp_path)
    push(checkpoint, "step 10")
    join()

    assert ("repo", "someone/repo", "model", "True") in fake.calls
    assert ("folder", "checkpoint-10", "step 10") in fake.calls
    assert ("file", "logs/metrics.jsonl") in fake.calls
    assert ("file", "logs/samples.jsonl") in fake.calls
    # run.json is written by main *before* the first checkpoint push; when it is missing the
    # upload must skip it rather than raise.
    assert ("file", "logs/run.json") not in fake.calls


def test_config_push_uploads_logs_without_a_folder(tmp_path, monkeypatch) -> None:
    (tmp_path / "run.json").write_text("{}")

    push, join, fake = pusher(monkeypatch, tmp_path)
    push(None, "run config")
    join()

    assert ("file", "logs/run.json") in fake.calls
    assert not [call for call in fake.calls if call[0] == "folder"]


def test_the_two_ranks_resume_from_the_same_checkpoint(tmp_path: pathlib.Path) -> None:
    """Rank 1 must read what rank 0 downloaded, not keep the word `hub` as a path.

    The first two-card run died with `ValueError: Can't find a valid checkpoint at hub`: the
    download was hidden behind `if IS_MAIN`, and rank 1 was left holding the literal value of
    `--resume`. Both ranks now decide from the same directory, so the test pins the lookup.
    """
    from lfm3_sft import hub_checkpoints

    assert hub_checkpoints(tmp_path / "hub") == []
    pulled = tmp_path / "hub"
    for name in ("checkpoint-10", "checkpoint-2", "checkpoint-30", "lora"):
        (pulled / name).mkdir(parents=True)
    assert [path.name for path in hub_checkpoints(pulled)] == [
        "checkpoint-2",
        "checkpoint-10",
        "checkpoint-30",
    ]
