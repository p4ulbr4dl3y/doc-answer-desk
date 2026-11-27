"""Owner-only files hold exactly the bytes of their text, on every platform."""

from __future__ import annotations

from pathlib import Path

from ocrrag_lib_fsutil import open_private, write_private_text


def test_private_text_is_written_byte_for_byte(tmp_path: Path) -> None:
    """Windows text mode turned LF into CRLF, so a published ruling stopped hashing to the
    document id its ticket linked to, and the link said «файл удалён» after a restart."""
    target = tmp_path / "ruling.md"
    write_private_text(target, "# Разъяснение\n\n1.1. Правило.\n")
    assert target.read_bytes() == "# Разъяснение\n\n1.1. Правило.\n".encode()
    with open_private(tmp_path / "log.jsonl", "a") as handle:
        handle.write('{"a": 1}\n')
    assert (tmp_path / "log.jsonl").read_bytes() == b'{"a": 1}\n'
