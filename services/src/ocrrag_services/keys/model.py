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

`store.py` keeps the file on disk; `pg.py` keeps the same records in Postgres; `backend.py`
picks between them. This module holds the shared vocabulary: the record shapes, the
lifetime rules and the error types.
"""

from __future__ import annotations

import hashlib
import os
import secrets
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Final, Literal

from ocrrag_core import ConfigError, TransientError
from pydantic import BaseModel, ConfigDict, Field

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
    "feedback:read",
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


class KeyFailure(Exception):
    """Base for the three ways a key operation can be refused."""


class KeyNotFound(KeyFailure):
    """No such key, or the id is not one we minted."""


class KeyConflict(KeyFailure):
    """The operation would break the deployment: the last administrator, for now."""


class KeyInvalid(KeyFailure):
    """The request itself is unusable: an empty name, an unknown scope, a past expiry."""


class KeyStoreUnavailable(TransientError):
    """The keys database did not answer: an outage, not anything the caller sent.

    Deliberately not a `KeyFailure`. Those three are refusals of a request (404, 409,
    400); this is the store being down, and reporting it as `KeyInvalid` told a client
    its valid request was malformed — with a fragment of SQL as the explanation — and
    told the operator nothing, because a 400 pages nobody. A `TransientError` answers
    503 with `Retry-After` through the handler every other dependency outage uses.
    """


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
    "DEFAULT_KEY_TTL_DAYS",
    "DEFAULT_MAX_KEY_TTL_DAYS",
    "FLUSH_INTERVAL_S",
    "KEYS_MAX_TTL_DAYS_ENV",
    "KEY_PREFIX",
    "KNOWN_SCOPES",
    "MAX_KEY_NAME",
    "SECRET_BYTES",
    "AuditAction",
    "AuditEvent",
    "Bucket",
    "CreatedKey",
    "KeyConflict",
    "KeyFailure",
    "KeyInvalid",
    "KeyModel",
    "KeyNotFound",
    "KeyRecord",
    "KeyStatus",
    "KeyStoreUnavailable",
    "KeyUsage",
    "digest_of",
    "hint_of",
    "max_key_ttl_days",
    "mint_secret",
    "validate_key_ttl_configuration",
]
