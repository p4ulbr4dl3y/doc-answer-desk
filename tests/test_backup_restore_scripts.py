"""Restore control flow with a fake Docker executable; never contact a real daemon."""

from __future__ import annotations

import gzip
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

# `backup.sh`/`restore.sh` drive docker compose on the Linux host that runs the stack. The
# fake `docker` here is a POSIX shell stub put first on PATH; Git Bash on Windows resolves
# the Windows tools instead, so the run says nothing about the scripts themselves.
pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="host scripts for the Linux docker compose deployment"
)

ROOT = Path(__file__).resolve().parents[1]
PASSWORDS = (
    "OCRAG_ADMIN_PASSWORD",
    "OCRAG_STORE_PASSWORD",
    "OCRAG_STATE_PASSWORD",
    "OCRAG_KEYS_PASSWORD",
    "OCRAG_AUDIT_PASSWORD",
)


@pytest.fixture
def sandbox(tmp_path: Path) -> tuple[Path, dict[str, str], Path]:
    # The script determines its repository from its own path: copy only the files it needs
    # so it cannot source the real .env, inspect production archives or call real Docker.
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    shutil.copy2(ROOT / "scripts/restore.sh", root / "scripts/restore.sh")
    shutil.copy2(ROOT / "scripts/backup.sh", root / "scripts/backup.sh")
    (root / "scripts/db_roles.sql").write_text("-- stub only\n", encoding="utf-8")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_docker = fake_bin / "docker"
    fake_docker.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "args = sys.argv[1:]\n"
        "with open(os.environ['DOCKER_LOG'], 'a', encoding='utf-8') as out:\n"
        "    out.write(json.dumps(args) + '\\n')\n"
        "needle = os.environ.get('FAIL_DOCKER_CONTAINS', '')\n"
        "if needle and any(needle in arg for arg in args):\n"
        "    sys.stdout.buffer.write(b'partial output')\n"
        "    sys.exit(17)\n"
        "if any('pg_dump' in arg for arg in args): sys.stdout.buffer.write(b'fake dump')\n"
        "elif 'tar' in args and os.environ.get('MOCK_DATA_TGZ'):\n"
        "    sys.stdout.buffer.write(open(os.environ['MOCK_DATA_TGZ'], 'rb').read())\n",
        encoding="utf-8",
    )
    fake_docker.chmod(0o755)
    fake_pg_restore = fake_bin / "pg_restore"
    fake_pg_restore.write_text(
        f"#!{sys.executable}\n"
        "import os, sys\n"
        "if os.environ.get('FAIL_PG_RESTORE'): sys.exit(19)\n"
        "if len(sys.argv) != 3 or sys.argv[1] != '--list': sys.exit(20)\n"
        "if open(sys.argv[2], 'rb').read() != b'fake dump': sys.exit(21)\n",
        encoding="utf-8",
    )
    fake_pg_restore.chmod(0o755)
    fake_ln = fake_bin / "ln"
    fake_ln.write_text(
        f"#!{sys.executable}\n"
        "import os, sys\n"
        "src, dst = sys.argv[1:]\n"
        "if os.environ.get('FAIL_DATA_LINK') and 'ocrrag-data-' in dst:\n"
        "    sys.exit(22)\n"
        "if os.environ.get('COLLIDE_DATA_LINK') and 'ocrrag-data-' in dst:\n"
        "    with open(dst, 'xb') as f: f.write(b'existing backup')\n"
        "try: os.link(src, dst)\n"
        "except OSError: sys.exit(23)\n",
        encoding="utf-8",
    )
    fake_ln.chmod(0o755)
    log = tmp_path / "docker.jsonl"
    env = {
        "PATH": f"{fake_bin}{os.pathsep}{os.defpath}",
        "HOME": str(tmp_path),
        "DOCKER_LOG": str(log),
        **dict.fromkeys(PASSWORDS, "test-only-secret"),
    }
    return root, env, log


def _backups(root: Path, name: str = "data with spaces.tgz") -> tuple[Path, Path]:
    directory = root / "backups"
    directory.mkdir(exist_ok=True)
    dump = directory / "database.dump"
    dump.write_bytes(b"not-a-real-dump: docker is a stub")
    archive = directory / name
    with tarfile.open(archive, "w:gz") as tar:
        content = b"example"
        info = tarfile.TarInfo("./uploads/example")
        info.size = len(content)
        tar.addfile(info, io.BytesIO(content))
    return dump, archive


def _run(root: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(root / "scripts/restore.sh"), *args],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _calls(log: Path) -> list[list[str]]:
    return (
        [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        if log.exists()
        else []
    )


@pytest.mark.parametrize("missing", PASSWORDS)
def test_missing_password_stops_before_any_docker_call(
    sandbox: tuple[Path, dict[str, str], Path], missing: str
) -> None:
    root, env, log = sandbox
    dump, archive = _backups(root)
    del env[missing]
    result = _run(root, env, str(dump), str(archive))
    assert result.returncode != 0
    assert missing in result.stderr
    assert _calls(log) == []


def test_missing_file_and_bad_tar_stop_before_docker(
    sandbox: tuple[Path, dict[str, str], Path],
) -> None:
    root, env, log = sandbox
    dump, archive = _backups(root)
    assert _run(root, env, "missing.dump", str(archive)).returncode != 0
    archive.write_bytes(b"not a tar")
    assert _run(root, env, str(dump), str(archive)).returncode != 0
    assert _calls(log) == []


def test_dump_list_failure_does_not_stop_api(sandbox: tuple[Path, dict[str, str], Path]) -> None:
    root, env, log = sandbox
    dump, archive = _backups(root)
    env["FAIL_DOCKER_CONTAINS"] = "--list"
    result = _run(root, env, str(dump), str(archive))
    assert result.returncode != 0
    calls = _calls(log)
    assert len(calls) == 1
    assert calls[0][-2:] == ["pg_restore", "--list"]


@pytest.mark.parametrize("absolute", [False, True])
def test_restore_order_and_archive_bind_path(
    sandbox: tuple[Path, dict[str, str], Path], absolute: bool
) -> None:
    root, env, log = sandbox
    dump, archive = _backups(root)
    data_arg = str(archive) if absolute else str(archive.relative_to(root))
    result = _run(root, env, str(dump), data_arg)
    assert result.returncode == 0, result.stderr
    calls = _calls(log)
    assert len(calls) == 7
    assert calls[0][-2:] == ["pg_restore", "--list"]
    assert calls[1][-3:] == ["stop", "api", "web"]
    assert "psql" in calls[2]
    assert "psql" in calls[4]
    assert "--exit-on-error" in calls[3][-1]
    assert calls[5][calls[5].index("-v") + 1] == f"{archive}:/tmp/restore.tgz:ro"
    assert calls[6][-2:] == ["up", "-d"]
    assert "test-only-secret" not in result.stdout + result.stderr + log.read_text(encoding="utf-8")


def test_restore_failure_never_restarts_services(
    sandbox: tuple[Path, dict[str, str], Path],
) -> None:
    root, env, log = sandbox
    dump, archive = _backups(root)
    env["FAIL_DOCKER_CONTAINS"] = "--exit-on-error"
    assert _run(root, env, str(dump), str(archive)).returncode != 0
    calls = _calls(log)
    assert len(calls) == 4
    assert calls[1][-3:] == ["stop", "api", "web"]
    assert all("up" not in call for call in calls)


def test_ambiguous_docker_bind_path_is_rejected(
    sandbox: tuple[Path, dict[str, str], Path],
) -> None:
    root, env, log = sandbox
    dump, archive = _backups(root, "archive:ambiguous.tgz")
    result = _run(root, env, str(dump), str(archive))
    assert result.returncode != 0
    assert "cannot contain ':'" in result.stderr
    assert _calls(log) == []


def test_valid_gzip_but_invalid_tar_stops_before_docker(
    sandbox: tuple[Path, dict[str, str], Path],
) -> None:
    root, env, log = sandbox
    dump, archive = _backups(root)
    archive.write_bytes(gzip.compress(b"not a tar archive"))
    assert _run(root, env, str(dump), str(archive)).returncode != 0
    assert _calls(log) == []


def test_wrong_argument_count_stops_before_docker(
    sandbox: tuple[Path, dict[str, str], Path],
) -> None:
    root, env, log = sandbox
    dump, archive = _backups(root)
    assert _run(root, env).returncode == 2
    assert _run(root, env, str(dump), str(archive), "extra").returncode == 2
    assert _calls(log) == []


def test_newline_in_archive_path_is_rejected(sandbox: tuple[Path, dict[str, str], Path]) -> None:
    root, env, log = sandbox
    dump, archive = _backups(root, "archive\n.tgz")
    result = _run(root, env, str(dump), str(archive))
    assert result.returncode != 0
    assert "cannot contain newlines" in result.stderr
    assert _calls(log) == []


def _run_backup(root: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(root / "scripts/backup.sh"), *args],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _valid_backup_input(root: Path, env: dict[str, str]) -> None:
    _, archive = _backups(root)
    env["MOCK_DATA_TGZ"] = str(archive)


def test_backup_creates_private_unique_pairs_without_overwriting(
    sandbox: tuple[Path, dict[str, str], Path],
) -> None:
    root, env, log = sandbox
    _valid_backup_input(root, env)
    # Force both runs into the exact same second; the random suffix must keep them apart.
    fake_bin = Path(env["PATH"].split(os.pathsep)[0])
    date = fake_bin / "date"
    date.write_text("#!/bin/sh\nprintf '20261110-030000\\n'\n", encoding="utf-8")
    date.chmod(0o755)
    target = root / "backup output with spaces"
    first = _run_backup(root, env, str(target))
    second = _run_backup(root, env, str(target))
    assert first.returncode == 0, first.stderr
    assert second.returncode == 0, second.stderr
    dumps = sorted(target.glob("ocrrag-*.dump"))
    archives = sorted(target.glob("ocrrag-data-*.tgz"))
    assert len(dumps) == 2
    assert len(archives) == 2
    for dump in dumps:
        run_id = dump.name.removeprefix("ocrrag-").removesuffix(".dump")
        assert (target / f"ocrrag-data-{run_id}.tgz").is_file()
    assert all(path.stat().st_mode & 0o777 == 0o600 for path in [*dumps, *archives])
    assert target.stat().st_mode & 0o777 == 0o700
    assert not list(target.glob(".ocrrag-*"))
    calls = _calls(log)
    assert len(calls) == 4
    assert all("--exclude=./cache" in call for call in calls if "tar" in call)
    assert "test-only-secret" not in first.stdout + first.stderr + log.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "failure", ["pg_dump", "tar", "pg_restore", "bad_archive", "bad_tar", "link"]
)
def test_backup_failure_removes_only_its_own_outputs(
    sandbox: tuple[Path, dict[str, str], Path], failure: str
) -> None:
    root, env, _ = sandbox
    _valid_backup_input(root, env)
    target = root / "target"
    target.mkdir()
    existing = target / "ocrrag-previous.dump"
    existing.write_bytes(b"must not change")
    if failure in {"pg_dump", "tar"}:
        env["FAIL_DOCKER_CONTAINS"] = failure
    elif failure == "pg_restore":
        env["FAIL_PG_RESTORE"] = "1"
    elif failure == "bad_archive":
        Path(env["MOCK_DATA_TGZ"]).write_bytes(b"corrupt")
    elif failure == "bad_tar":
        Path(env["MOCK_DATA_TGZ"]).write_bytes(gzip.compress(b"not a tar archive"))
    else:
        env["FAIL_DATA_LINK"] = "1"
    result = _run_backup(root, env, str(target))
    assert result.returncode != 0
    assert existing.read_bytes() == b"must not change"
    assert sorted(path.name for path in target.iterdir()) == [existing.name]


def test_backup_collision_does_not_remove_existing_file(
    sandbox: tuple[Path, dict[str, str], Path],
) -> None:
    root, env, _ = sandbox
    _valid_backup_input(root, env)
    env["COLLIDE_DATA_LINK"] = "1"
    target = root / "target"
    result = _run_backup(root, env, str(target))
    assert result.returncode != 0
    remaining = list(target.iterdir())
    assert len(remaining) == 1
    assert remaining[0].name.startswith("ocrrag-data-")
    assert remaining[0].read_bytes() == b"existing backup"


def test_backup_missing_password_does_not_create_target(
    sandbox: tuple[Path, dict[str, str], Path],
) -> None:
    root, env, log = sandbox
    del env["OCRAG_ADMIN_PASSWORD"]
    target = root / "target"
    assert _run_backup(root, env, str(target)).returncode != 0
    assert not target.exists()
    assert _calls(log) == []


def test_backup_rejects_extra_arguments(sandbox: tuple[Path, dict[str, str], Path]) -> None:
    root, env, log = sandbox
    assert _run_backup(root, env, "first", "second").returncode == 2
    assert _calls(log) == []


def test_backup_missing_verifier_fails_before_mkdir_or_docker(
    sandbox: tuple[Path, dict[str, str], Path],
) -> None:
    root, env, log = sandbox
    fake_bin = Path(env["PATH"].split(os.pathsep)[0])
    (fake_bin / "pg_restore").unlink()
    (fake_bin / "dirname").symlink_to(shutil.which("dirname"))
    env["PATH"] = str(fake_bin)
    target = root / "target"
    result = subprocess.run(
        ["/bin/bash", str(root / "scripts/backup.sh"), str(target)],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "missing required command: pg_restore" in result.stderr
    assert not target.exists()
    assert _calls(log) == []
