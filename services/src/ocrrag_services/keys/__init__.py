"""The public vocabulary of API keys (ADR-0041, ADR-0073 §3).

Keys are created by an administrator, each with a name a person recognises, its own
scopes, a mandatory expiry, and an append-only log of what was done to it. A secret is
never stored, only its SHA-256; revoking or narrowing the last `keys:admin` key is
refused. `model` holds the shared record shapes and lifetime rules, `store` is the JSON
file backend, `pg` the Postgres one, `backend` picks between them; this module is the
public name the HTTP adapter imports.
"""

from __future__ import annotations

from .audit import AUDIT_TAIL_BYTES, MIN_LINE_BYTES, read_audit_tail
from .backend import (
    DEFAULT_KEYS_DSN,
    KEYS_BACKEND_ENV,
    KEYS_DSN_ENV,
    KEYS_IMPORT_ENV,
    KeyStoreLike,
    open_keys_store,
)
from .model import (
    ADMIN_SCOPE,
    AUDIT_NAME,
    DEFAULT_KEY_TTL_DAYS,
    DEFAULT_MAX_KEY_TTL_DAYS,
    FLUSH_INTERVAL_S,
    KEY_PREFIX,
    KEYS_MAX_TTL_DAYS_ENV,
    KNOWN_SCOPES,
    MAX_KEY_NAME,
    SECRET_BYTES,
    AuditAction,
    AuditEvent,
    Bucket,
    CreatedKey,
    KeyConflict,
    KeyFailure,
    KeyInvalid,
    KeyModel,
    KeyNotFound,
    KeyRecord,
    KeyStatus,
    KeyStoreUnavailable,
    KeyUsage,
    digest_of,
    hint_of,
    max_key_ttl_days,
    mint_secret,
    validate_key_ttl_configuration,
)
from .paths import DEFAULT_KEYS_PATH, KEYS_FILE_ENV, default_keys_path
from .store import KeyStore

__all__ = [
    "ADMIN_SCOPE",
    "AUDIT_NAME",
    "AUDIT_TAIL_BYTES",
    "DEFAULT_KEYS_DSN",
    "DEFAULT_KEYS_PATH",
    "DEFAULT_KEY_TTL_DAYS",
    "DEFAULT_MAX_KEY_TTL_DAYS",
    "FLUSH_INTERVAL_S",
    "KEYS_BACKEND_ENV",
    "KEYS_DSN_ENV",
    "KEYS_FILE_ENV",
    "KEYS_IMPORT_ENV",
    "KEYS_MAX_TTL_DAYS_ENV",
    "KEY_PREFIX",
    "KNOWN_SCOPES",
    "MAX_KEY_NAME",
    "MIN_LINE_BYTES",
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
    "KeyStore",
    "KeyStoreLike",
    "KeyStoreUnavailable",
    "KeyUsage",
    "default_keys_path",
    "digest_of",
    "hint_of",
    "max_key_ttl_days",
    "mint_secret",
    "open_keys_store",
    "read_audit_tail",
    "validate_key_ttl_configuration",
]
