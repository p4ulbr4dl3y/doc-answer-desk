"""Private staging of multipart uploads: chunked spill to owner-only files.

Litestar parses multipart into an `UploadFile` backed by a spooled temp file. Reading it
whole (`await file.read(MAX + 1)`) puts up to 64 MiB per request into RAM with no bound
on how many requests do it at once (F-09). This module is the other half of the fix: the
route reads the upload in small chunks and spills them to a 0600 file under the uploads
root, aborting as soon as the size passes the limit. RAM per request stays flat; the
limit on concurrent requests is a semaphore on `app.state` (`OCRAG_MAX_CONCURRENT_UPLOADS`).
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import anyio
from litestar.datastructures import UploadFile
from ocrrag_core import ConfigError, PermanentError
from ocrrag_lib_fsutil import ensure_private_dir, open_private
from ocrrag_lib_storage import MAX_UPLOAD_BYTES

# One chunk is a rounding error next to a 64 MiB upload; the route never holds more.
UPLOAD_CHUNK_BYTES: Final[int] = 64 * 1024
# How many multipart uploads one process stages at once (F-09). A phone scan stages
# up to 64 MiB, so the bound is also a bound on staging RAM; past it the route answers
# 503 and the client retries. Profile B runs one worker per container (ADR-0073 §9),
# so the cluster-wide bound is replicas × this value, plus `limit_conn` at the edge.
MAX_UPLOADS_ENV: Final[str] = "OCRAG_MAX_CONCURRENT_UPLOADS"
DEFAULT_MAX_CONCURRENT_UPLOADS: Final[int] = 4
# Where parsing happens (F-11, ADR-0074 §6). `off` (default) parses in-process:
# profile A, the CLI and every test. `on` submits to the shared Postgres queue and
# never runs a job here: the `ocrrag-worker` container consumes it.
PARSE_WORKER_ENV: Final[str] = "OCRAG_PARSE_WORKER"


@dataclass(frozen=True, slots=True)
class SpilledUpload:
    """An upload staged on disk, ready for the existing `stage_upload` use case.

    `digest` is the SHA-256 of the spilled bytes, computed incrementally while spilling,
    so the route can log it without re-reading the file. `size` is the exact byte count.
    """

    path: Path
    digest: str
    size: int


def upload_slots_from_env() -> int:
    """The staging semaphore size, from the environment (F-09)."""
    raw = os.environ.get(MAX_UPLOADS_ENV, str(DEFAULT_MAX_CONCURRENT_UPLOADS)).strip()
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{MAX_UPLOADS_ENV} must be a positive integer, got {raw!r}") from None
    if value < 1:
        raise ConfigError(f"{MAX_UPLOADS_ENV} must be a positive integer, got {value!r}")
    return value


def parse_worker_enabled(*, shared_queue: bool) -> bool:
    """Whether this process must not run ingest jobs itself (F-11).

    `on` with a file journal would park every upload in a journal nobody reads, so it
    is refused at startup instead of stalling uploads silently.
    """
    raw = os.environ.get(PARSE_WORKER_ENV, "off").strip().lower()
    if raw in ("off", "0", "false", "no"):
        return False
    if raw in ("on", "1", "true", "yes", "worker"):
        if not shared_queue:
            raise ConfigError(
                f"{PARSE_WORKER_ENV}=on needs the shared Postgres queue "
                "(OCRAG_JOBS_BACKEND=pg); with a file journal this process "
                "must run its own jobs"
            )
        return True
    raise ConfigError(f"{PARSE_WORKER_ENV} must be 'off' or 'on', got {raw!r}")


def staging_root(uploads_root: str | Path) -> Path:
    """Where spilled uploads wait: a private subdir of the uploads root, never the root."""
    root = Path(uploads_root).expanduser() / ".staging"
    ensure_private_dir(root)
    return root


async def spill_upload(
    file: UploadFile,
    *,
    root: str | Path,
    limit: int | None = None,
) -> SpilledUpload:
    """Read `file` in chunks into a 0600 staging file; refuse past `limit`.

    The read stops at `limit + 1`: enough to name the violation without buffering a
    runaway body. The staging file keeps a random name (never the client-supplied one),
    so a name can never escape into a path. The caller deletes the staging file after
    the use case persisted the bytes; a crash leaves an unreferenced 0600 file, not a
    partial blob.
    """
    # Resolved at call time so tests can shrink the bound without touching production.
    bound = MAX_UPLOAD_BYTES if limit is None else limit
    # Path work and the 0600 open happen off the loop; only the chunk reads interleave.
    temporary, handle = await anyio.to_thread.run_sync(_prepare_staging, root)
    digest = hashlib.sha256()
    size = 0
    try:
        while True:
            chunk = await file.read(UPLOAD_CHUNK_BYTES)
            if not chunk:
                break
            size += len(chunk)
            if size > bound:
                raise PermanentError(f"upload is larger than {bound} bytes")
            digest.update(chunk)
            await anyio.to_thread.run_sync(handle.write, chunk)
        await anyio.to_thread.run_sync(_finish_staging, handle)
    except BaseException:
        await anyio.to_thread.run_sync(_abort_staging, temporary, handle)
        raise
    finally:
        await file.close()
    return SpilledUpload(path=temporary, digest=digest.hexdigest(), size=size)


def _prepare_staging(root: str | Path) -> tuple[Path, Any]:
    """Create the staging dir and open a random-named 0600 temp file inside it."""
    staged = Path(root).expanduser()
    ensure_private_dir(staged)
    # Random name, never the client-supplied one: a name cannot escape into a path.
    temporary = staged / f".upload.{os.getpid()}.{secrets.token_hex(8)}.tmp"
    return temporary, open_private(temporary, "wb")


def _finish_staging(handle: Any) -> None:
    """Flush, fsync and close a staged file: a crash never leaves a partial blob."""
    try:
        handle.flush()
        os.fsync(handle.fileno())
    finally:
        handle.close()


def _abort_staging(temporary: Path, handle: Any) -> None:
    """Close and remove a staging file a refused upload left behind."""
    with contextlib.suppress(OSError):
        handle.close()
    temporary.unlink(missing_ok=True)


__all__ = [
    "DEFAULT_MAX_CONCURRENT_UPLOADS",
    "MAX_UPLOADS_ENV",
    "PARSE_WORKER_ENV",
    "UPLOAD_CHUNK_BYTES",
    "SpilledUpload",
    "parse_worker_enabled",
    "spill_upload",
    "staging_root",
    "upload_slots_from_env",
]
