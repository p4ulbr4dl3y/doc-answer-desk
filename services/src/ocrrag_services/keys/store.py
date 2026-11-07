"""The JSON keys file and its audit log: one writer, atomic replacement, async disk work.

`KeyStore` is the file backend named by `OCRAG_KEYS_BACKEND=file` (the default). The API is
a single process with an in-process job queue, so a JSON document replaced atomically next
to an append-only audit log is consistent for it; a multi-replica deployment needs the
database-backed store in `pg.py` instead. Disk work never runs on the event loop: writes,
`fsync`, `replace` and the audit read go through `anyio.to_thread.run_sync`, serialised by
one `anyio.Lock` per store.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import time
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

import anyio

from ocrrag_lib_fsutil import ensure_private_dir, open_private

from .audit import read_audit_tail
from .model import (
    ADMIN_SCOPE,
    AUDIT_NAME,
    FLUSH_INTERVAL_S,
    AuditAction,
    AuditEvent,
    Bucket,
    CreatedKey,
    KeyConflict,
    KeyInvalid,
    KeyNotFound,
    KeyRecord,
    _check_expiry,
    _clean_name,
    _clean_scopes,
    _effective_expiry,
    _now,
    digest_of,
    hint_of,
    mint_secret,
)
from .paths import default_keys_path

logger = logging.getLogger(__name__)


class KeyStore:
    """The keys file and its audit log. Single writer, atomic replacement, async disk work."""

    def __init__(self, path: Path, records: dict[str, KeyRecord], audit_path: Path) -> None:
        self._path = path
        self._audit_path = audit_path
        self._records = records
        self._flushed_at = 0.0
        self._lock: anyio.Lock | None = None
        # Per-instance temp name: two stores or two processes never share one temp file.
        self._temporary = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")

    # --- lifecycle ----------------------------------------------------------

    @classmethod
    def open(cls, path: str | Path | None = None) -> KeyStore:
        """Load the file, or start an empty store. A broken file stops the API.

        `path=None` follows `OCRAG_KEYS_FILE` at call time; an explicit path always wins.
        Silently starting empty would look identical to "all keys were deleted" and would
        hand a fresh deployment an empty key list with working tokens missing, so a
        read or parse failure is a configuration error, not a default. Runs before the first
        request, so this one read stays synchronous.
        """
        resolved = Path(path).expanduser() if path is not None else default_keys_path()
        store = cls(resolved, {}, resolved.with_name(AUDIT_NAME))
        if not resolved.exists():
            return store
        try:
            payload = json.loads(resolved.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise KeyInvalid(f"cannot read keys file {resolved}: {exc}") from exc
        raw = payload.get("keys") if isinstance(payload, dict) else None
        if not isinstance(raw, list):
            raise KeyInvalid(f"keys file {resolved} has no 'keys' list")
        for item in raw:
            record = KeyRecord.model_validate(item)
            store._records[record.id] = record
        return store

    async def aclose(self) -> None:
        """Flush pending counters; a clean shutdown must not lose usage."""
        await self._flush()

    # --- reads --------------------------------------------------------------

    @property
    def path(self) -> Path:
        return self._path

    async def list(self) -> tuple[KeyRecord, ...]:
        """Newest first, then by name: the screen reads names more often than dates."""
        return tuple(
            sorted(
                self._records.values(), key=lambda item: (item.created_at, item.name), reverse=True
            )
        )

    async def by_digest(self, digest: str) -> KeyRecord | None:
        for record in self._records.values():
            if secrets.compare_digest(record.digest, digest):
                return record
        return None

    async def get(self, key_id: str) -> KeyRecord:
        record = self._records.get(key_id)
        if record is None:
            raise KeyNotFound(f"unknown key {key_id!r}")
        return record

    async def stale(self, days: int = 30) -> tuple[KeyRecord, ...]:
        """Live keys nobody used in `days`: the list an administrator acts on.

        A key that was never used is measured from when it was issued, not from the epoch:
        a secret handed out this morning is not "unused for thirty days".
        """
        now = _now()
        cutoff = now.timestamp() - days * 86_400
        return tuple(
            record
            for record in await self.list()
            if record.is_live(now)
            and (record.last_used_at or record.created_at).timestamp() < cutoff
        )

    async def audit(self, limit: int = 50) -> tuple[AuditEvent, ...]:
        return await anyio.to_thread.run_sync(self._read_audit, limit)

    def _read_audit(self, limit: int) -> tuple[AuditEvent, ...]:
        """Only the tail is read: the log grows without limit and reading it must not."""
        return read_audit_tail(self._audit_path, AuditEvent, limit)

    # --- writes -------------------------------------------------------------

    async def create(
        self,
        *,
        name: str,
        scopes: Sequence[str],
        expires_at: datetime | None,
        actor: str,
    ) -> CreatedKey:
        clean_name = _clean_name(name)
        clean_scopes = _clean_scopes(scopes)
        expires_at = _effective_expiry(expires_at)
        secret = mint_secret()
        record = KeyRecord(
            id=secrets.token_hex(8),
            name=clean_name,
            hint=hint_of(secret),
            digest=digest_of(secret),
            scopes=clean_scopes,
            created_at=_now(),
            created_by=actor,
            expires_at=expires_at,
        )
        self._records[record.id] = record
        await self._commit("create", record, actor, f"scopes={','.join(clean_scopes)}")
        return CreatedKey(key=record, secret=secret)

    async def update(
        self,
        key_id: str,
        *,
        actor: str,
        name: str | None = None,
        scopes: Sequence[str] | None = None,
        expires_at: datetime | None = None,
        clear_expiry: bool = False,
    ) -> KeyRecord:
        """Change rights, name or life. `None` means "leave it"; `clear_expiry` means "never".

        The two are different answers to the same field, which is why a timestamp alone
        cannot carry them: `null` from a client usually means "unchanged".
        """
        record = await self.get(key_id)
        changes: dict[str, object] = {}
        if name is not None:
            changes["name"] = _clean_name(name)
        if scopes is not None:
            clean_scopes = _clean_scopes(scopes)
            if record.has(ADMIN_SCOPE) and ADMIN_SCOPE not in clean_scopes:
                self._refuse_last_admin(key_id, "narrowing")
            changes["scopes"] = clean_scopes
        if clear_expiry:
            raise KeyInvalid("an API key must have an expiry")
        elif expires_at is not None:
            _check_expiry(expires_at)
            changes["expires_at"] = expires_at
        if not changes:
            return record
        updated = record.model_copy(update=changes)
        self._records[key_id] = updated
        detail = ", ".join(f"{field}={value}" for field, value in changes.items())
        await self._commit("update", updated, actor, detail)
        return updated

    async def rotate(self, key_id: str, *, actor: str) -> CreatedKey:
        """A new secret for the same key: same id, same rights, same dialogues."""
        record = await self.get(key_id)
        if record.revoked_at is not None:
            raise KeyConflict("a revoked key cannot be rotated; create a new one")
        secret = mint_secret()
        updated = record.model_copy(
            update={
                "hint": hint_of(secret),
                "digest": digest_of(secret),
                "expires_at": record.expires_at or _effective_expiry(None),
            }
        )
        self._records[key_id] = updated
        await self._commit("rotate", updated, actor, f"hint={updated.hint}")
        return CreatedKey(key=updated, secret=secret)

    async def revoke(self, key_id: str, *, actor: str) -> KeyRecord:
        record = await self.get(key_id)
        if record.revoked_at is not None:
            return record
        self._refuse_last_admin(key_id, "revoking")
        updated = record.model_copy(update={"revoked_at": _now()})
        self._records[key_id] = updated
        await self._commit("revoke", updated, actor)
        return updated

    async def touch(self, key_id: str, bucket: Bucket | None = None) -> None:
        """Record use: two integer adds, plus a flush at most every `FLUSH_INTERVAL_S`."""
        record = self._records.get(key_id)
        if record is None:
            return
        counters = {"requests": record.usage.requests + 1}
        if bucket is not None and bucket != "requests":
            counters[bucket] = getattr(record.usage, bucket) + 1
        usage = record.usage.model_copy(update=counters)
        self._records[key_id] = record.model_copy(update={"last_used_at": _now(), "usage": usage})
        if time.monotonic() - self._flushed_at >= FLUSH_INTERVAL_S:
            await self._flush()

    def count_refusal(self, key_id: str) -> None:
        record = self._records.get(key_id)
        if record is None:
            return
        usage = record.usage.model_copy(update={"refusals": record.usage.refusals + 1})
        self._records[key_id] = record.model_copy(update={"usage": usage})

    # --- internals ----------------------------------------------------------

    def _refuse_last_admin(self, key_id: str, action: str) -> None:
        record = self._records.get(key_id)
        if record is None:
            raise KeyNotFound(f"unknown key {key_id!r}")
        if not record.has(ADMIN_SCOPE):
            return
        others = [
            other
            for other in self._records.values()
            if other.id != key_id and other.has(ADMIN_SCOPE) and other.is_live(_now())
        ]
        if not others:
            raise KeyConflict(
                f"{action} the last key with {ADMIN_SCOPE} would leave nobody able to manage keys"
            )

    async def _commit(
        self, action: AuditAction, record: KeyRecord, actor: str, detail: str = ""
    ) -> None:
        """One critical section: the audit line and the keys file land in that order."""
        event = AuditEvent(
            at=_now(),
            actor=actor or "unknown",
            action=action,
            key_id=record.id,
            name=record.name,
            detail=detail,
        )
        self._lock = self._lock or anyio.Lock()
        async with self._lock:
            try:
                await anyio.to_thread.run_sync(self._append_audit, event.model_dump_json() + "\n")
            except OSError as exc:
                # A key operation that succeeded must not fail on its log line; the gap is visible.
                logger.warning("audit entry not written: %s", exc)
            await self._write_locked()

    def _append_audit(self, line: str) -> None:
        ensure_private_dir(self._audit_path.parent)
        with open_private(self._audit_path, "a") as handle:
            handle.write(line)

    async def _flush(self) -> None:
        self._lock = self._lock or anyio.Lock()
        async with self._lock:
            await self._write_locked()

    async def _write_locked(self) -> None:
        payload = {
            "version": 1,
            "keys": [
                record.model_dump(mode="json")
                for record in sorted(self._records.values(), key=lambda item: item.created_at)
            ],
        }
        await anyio.to_thread.run_sync(self._write_payload, payload)
        self._flushed_at = time.monotonic()

    def _write_payload(self, payload: dict[str, object]) -> None:
        """Write-then-rename, all of it off the event loop: readers see old or new, never half."""
        ensure_private_dir(self._path.parent)
        with open_private(self._temporary, "w") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        # The temp file is already 0600, so the rename cannot widen an existing 0644 file.
        os.replace(self._temporary, self._path)



__all__ = ["KeyStore"]
