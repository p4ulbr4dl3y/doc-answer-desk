"""API keys as objects: a name, its own rights, a life cycle, and a secret shown once.

The deployment file (`OCRAG_AUTH_TOKENS_FILE`) said *whether* a token may come in; it could
not say *who* it is, what it may do, or when it stops. This module is the second half: keys
created by an administrator, each with a name a person recognises, its own scopes, a
mandatory expiry, and an append-only log of what was done to it (ADR-0041).

Two rules are enforced here rather than in the UI, because they are the reason the feature
exists at all:

- **A secret is never stored.** Only its SHA-256 is, so an administrator cannot read a
  colleague's key back, and a leaked keys file is not a set of working credentials.
- **The last administrator cannot be locked out.** Revoking or narrowing the last key that
  holds `keys:admin` is refused: the alternative is a deployment nobody can administer
  without editing files on the host.

Storage is one JSON document replaced atomically, next to an append-only audit log. The API
is a single process with an in-process job queue, so this is consistent for it; a
multi-replica deployment needs a database-backed store and that is a different decision.
Disk work never runs on the event loop: writes, `fsync`, `replace` and the audit read go
through `anyio.to_thread.run_sync`, serialised by one `anyio.Lock` per store.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import time
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final, Literal

import anyio
from ocrrag_core import ConfigError
from pydantic import BaseModel, ConfigDict, Field

from .audit import read_audit_tail
from .data_paths import DEFAULT_KEYS_PATH, KEYS_FILE_ENV, default_keys_path
from .private_fs import ensure_private_dir, open_private

logger = logging.getLogger(__name__)

KEYS_MAX_TTL_DAYS_ENV: Final[str] = "OCRAG_KEYS_MAX_TTL_DAYS"
DEFAULT_KEY_TTL_DAYS: Final[int] = 90
DEFAULT_MAX_KEY_TTL_DAYS: Final[int] = 365

KEY_PREFIX: Final[str] = "ocr_"
SECRET_BYTES: Final[int] = 32
ADMIN_SCOPE: Final[str] = "keys:admin"
KNOWN_SCOPES: Final[tuple[str, ...]] = (
    "ask",
    "search",
    "ingest",
    "sessions:read",
    "sessions:write",
    ADMIN_SCOPE,
)
MAX_KEY_NAME: Final[int] = 80
# Usage counters move on every request; writing the whole file that often would turn a
# read-only screen into disk churn. A crash can lose a few seconds of counters, never a key.
FLUSH_INTERVAL_S: Final[float] = 5.0
AUDIT_NAME: Final[str] = "audit.jsonl"

Bucket = Literal["requests", "questions", "searches", "uploads", "refusals"]
KeyStatus = Literal["active", "expired", "revoked"]
AuditAction = Literal["create", "update", "rotate", "revoke"]

_UNSET: Final = object()


class KeyFailure(Exception):
    """Base for the three ways a key operation can be refused."""


class KeyNotFound(KeyFailure):
    """No such key, or the id is not one we minted."""


class KeyConflict(KeyFailure):
    """The operation would break the deployment: the last administrator, for now."""


class KeyInvalid(KeyFailure):
    """The request itself is unusable: an empty name, an unknown scope, a past expiry."""


class KeyModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class KeyUsage(KeyModel):
    """What a key has done, counted where the request is authenticated.

    Counters answer the question an administrator actually has - is this key still needed -
    and they are aggregates: which documents or questions a colleague saw is not recorded
    here, on purpose (ADR-0041).
    """

    requests: int = 0
    questions: int = 0
    searches: int = 0
    uploads: int = 0
    refusals: int = 0


class KeyRecord(KeyModel):
    id: str = Field(min_length=8, max_length=64)
    name: str = Field(min_length=1, max_length=MAX_KEY_NAME)
    hint: str = Field(min_length=1, max_length=32)
    digest: str = Field(min_length=64, max_length=64)
    scopes: tuple[str, ...] = ()
    created_at: datetime
    created_by: str = ""
    expires_at: datetime | None = None
    revoked_at: datetime | None = None
    last_used_at: datetime | None = None
    usage: KeyUsage = KeyUsage()

    @property
    def subject(self) -> str:
        """Stable across rename and rotation: the sessions of a person survive both."""
        return f"key:{self.id}"

    def status_at(self, now: datetime) -> KeyStatus:
        if self.revoked_at is not None:
            return "revoked"
        if self.expires_at is not None and self.expires_at <= now:
            return "expired"
        return "active"

    def is_live(self, now: datetime) -> bool:
        return self.status_at(now) == "active"

    def has(self, scope: str) -> bool:
        return scope in self.scopes


class AuditEvent(KeyModel):
    at: datetime
    actor: str
    action: AuditAction
    key_id: str
    name: str
    detail: str = ""


class CreatedKey(KeyModel):
    """One key and its secret - the only moment the secret exists outside the caller."""

    key: KeyRecord
    secret: str


def mint_secret() -> str:
    """32 bytes of entropy, prefixed so a leaked string is recognisable in a log or a scan."""
    return KEY_PREFIX + secrets.token_urlsafe(SECRET_BYTES)


def digest_of(secret: str) -> str:
    return hashlib.sha256(secret.strip().encode("utf-8")).hexdigest()


def hint_of(secret: str) -> str:
    """Enough to match a key against a log line, never enough to use it."""
    return f"{secret[:8]}…{secret[-4:]}"


def _now() -> datetime:
    return datetime.now(UTC)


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


def _clean_name(name: str) -> str:
    clean = " ".join(name.split())
    if not clean:
        raise KeyInvalid("a key needs a name: it is how a person is recognised in the list")
    if len(clean) > MAX_KEY_NAME:
        raise KeyInvalid(f"name is longer than {MAX_KEY_NAME} characters")
    return clean


def _clean_scopes(scopes: Iterable[str]) -> tuple[str, ...]:
    clean = tuple(dict.fromkeys(scope for scope in scopes if scope))
    if not clean:
        raise KeyInvalid("a key needs at least one scope")
    unknown = [scope for scope in clean if scope not in KNOWN_SCOPES]
    if unknown:
        raise KeyInvalid(f"unknown scopes: {', '.join(unknown)}")
    return clean


def max_key_ttl_days() -> int:
    """The deployer's ceiling for a newly issued or extended key lifetime."""
    raw = os.environ.get(KEYS_MAX_TTL_DAYS_ENV)
    if raw is None:
        return DEFAULT_MAX_KEY_TTL_DAYS
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{KEYS_MAX_TTL_DAYS_ENV} must be a positive integer") from exc
    if value < 1:
        raise ConfigError(f"{KEYS_MAX_TTL_DAYS_ENV} must be at least 1")
    return value


def validate_key_ttl_configuration() -> None:
    """Fail startup on a malformed lifetime ceiling rather than fail a later key create."""
    max_key_ttl_days()


def _effective_expiry(expires_at: datetime | None) -> datetime:
    """No supplied expiry means the documented 90-day lifetime, never an immortal key."""
    now = _now()
    default_days = min(DEFAULT_KEY_TTL_DAYS, max_key_ttl_days())
    effective = expires_at if expires_at is not None else now + timedelta(days=default_days)
    _check_expiry(effective, now=now)
    return effective


def _check_expiry(expires_at: datetime, *, now: datetime | None = None) -> None:
    if expires_at.tzinfo is None or expires_at.utcoffset() is None:
        raise KeyInvalid("expiry must carry a timezone")
    current = now or _now()
    if expires_at <= current:
        raise KeyInvalid("expiry is in the past: the key would never work")
    maximum = current + timedelta(days=max_key_ttl_days())
    if expires_at > maximum:
        raise KeyInvalid(f"expiry exceeds the maximum key lifetime of {max_key_ttl_days()} days")


__all__ = [
    "ADMIN_SCOPE",
    "AUDIT_NAME",
    "DEFAULT_KEYS_PATH",
    "DEFAULT_KEY_TTL_DAYS",
    "DEFAULT_MAX_KEY_TTL_DAYS",
    "KEYS_FILE_ENV",
    "KEYS_MAX_TTL_DAYS_ENV",
    "KEY_PREFIX",
    "KNOWN_SCOPES",
    "MAX_KEY_NAME",
    "AuditEvent",
    "Bucket",
    "CreatedKey",
    "KeyConflict",
    "KeyFailure",
    "KeyInvalid",
    "KeyNotFound",
    "KeyRecord",
    "KeyStatus",
    "KeyStore",
    "KeyUsage",
    "default_keys_path",
    "digest_of",
    "hint_of",
    "max_key_ttl_days",
    "mint_secret",
    "validate_key_ttl_configuration",
]
