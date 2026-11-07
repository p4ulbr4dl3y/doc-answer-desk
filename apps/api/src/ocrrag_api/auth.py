"""Authentication at the HTTP boundary (ADR-0021).

Secrets, tokens and HTTP status codes stay here: the core has no notion of a user and
`services` receives only a verified `Principal`. A token file is read once; only SHA-256
digests stay in memory, and comparisons are constant-time. Nothing in this module logs a
token or writes one into a response.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Final, Protocol

from litestar import Request
from ocrrag_core import ConfigError
from ocrrag_services import LOCAL_PRINCIPAL, Principal, Unauthenticated
from pydantic import BaseModel, ConfigDict, Field

from .keys import KEYS_FILE_ENV, default_keys_path, digest_of
from .keys_backend import KeyStoreLike

MODE_ENV: Final = "OCRAG_AUTH"
TOKENS_FILE_ENV: Final = "OCRAG_AUTH_TOKENS_FILE"
# `KEYS_FILE_ENV` is re-exported from `keys`: the keys file holds credentials and an audit
# log, and both belong next to the process that reads them.
SCOPES_ENV: Final = "OCRAG_AUTH_SCOPES"
LOOPBACK_HOSTS: Final = frozenset({"127.0.0.1", "::1", "localhost"})
# A token in the deployment file is the bootstrap credential: it loads the corpus, asks it
# questions and reads its own sessions. It does *not* mint, change or revoke keys - reading
# `tokens.txt` is already the deepest access a node has, and a file that never expires is
# the wrong place to keep the right to create credentials that do (F-05, ADR-0074 §2).
# Administration is a key created through the API, with its own scopes, expiry and audit
# trail; a deployment that wants the old behaviour says so explicitly with
# `OCRAG_AUTH_SCOPES`.
DEFAULT_SCOPES: Final[tuple[str, ...]] = (
    "ask",
    "search",
    "ingest",
    "sessions:read",
    "sessions:write",
)


class AuthMode(StrEnum):
    off = "off"
    token = "token"


class AuthSettings(BaseModel):
    """Deployment-side auth config. Secrets live in a file, never in the pipeline spec."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: AuthMode = AuthMode.off
    tokens_file: Path | None = None
    # `default_factory`, not a bound default: a test or a supervisor sets `OCRAG_KEYS_FILE`
    # for the process and every app built without an explicit path follows it.
    keys_file: Path = Field(default_factory=default_keys_path)
    scopes: tuple[str, ...] = DEFAULT_SCOPES

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> AuthSettings:
        values = os.environ if env is None else env
        raw_mode = values.get(MODE_ENV, AuthMode.off.value)
        try:
            mode = AuthMode(raw_mode)
        except ValueError as exc:
            known = ", ".join(mode.value for mode in AuthMode)
            raise ConfigError(f"{MODE_ENV} must be one of {known}, got {raw_mode!r}") from exc
        raw_file = values.get(TOKENS_FILE_ENV)
        raw_keys = values.get(KEYS_FILE_ENV)
        raw_scopes = values.get(SCOPES_ENV)
        if raw_scopes is None:
            scopes = DEFAULT_SCOPES
        else:
            scopes = tuple(scope.strip() for scope in raw_scopes.split(",") if scope.strip())
            if not scopes:
                # An explicitly empty list must not fall back to the full default set.
                raise ConfigError(f"{SCOPES_ENV} is set but names no scopes")
        return cls(
            mode=mode,
            tokens_file=Path(raw_file).expanduser() if raw_file else None,
            keys_file=Path(raw_keys).expanduser() if raw_keys else default_keys_path(),
            scopes=scopes,
        )

    def check_bind(self, host: str) -> None:
        """Fail before the pipeline is built: an open server is a config mistake, not a mode."""
        if self.mode is AuthMode.off and host not in LOOPBACK_HOSTS:
            raise ConfigError(
                f"{MODE_ENV}=off refuses to bind {host!r}; "
                f"set {MODE_ENV}=token and {TOKENS_FILE_ENV} to expose the API"
            )
        if self.mode is AuthMode.token and self.tokens_file is None:
            raise ConfigError(f"{MODE_ENV}=token requires {TOKENS_FILE_ENV}")

    def load_digests(self) -> tuple[bytes, ...]:
        """SHA-256 of every token in the file; the plaintext never stays in memory."""
        if self.tokens_file is None:
            raise ConfigError(f"{MODE_ENV}=token requires {TOKENS_FILE_ENV}")
        try:
            lines = self.tokens_file.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            raise ConfigError(f"cannot read {TOKENS_FILE_ENV} {self.tokens_file}: {exc}") from exc
        digests = tuple(
            _digest(token)
            for line in lines
            if (token := line.strip()) and not token.startswith("#")
        )
        if not digests:
            raise ConfigError(f"{TOKENS_FILE_ENV} {self.tokens_file} has no tokens")
        return digests


class Authenticator(Protocol):
    """One request in, one principal out, or `Unauthenticated`."""

    async def authenticate(self, request: Request) -> Principal: ...


class LocalAuthenticator:
    """Mode `off`: the loopback caller is the trust boundary, same as the CLI."""

    async def authenticate(self, request: Request) -> Principal:
        return LOCAL_PRINCIPAL


class BearerAuthenticator:
    """Mode `token`: every valid token gets the scopes from the deployment config."""

    def __init__(self, digests: Sequence[bytes], scopes: Sequence[str]) -> None:
        self._digests = tuple(digests)
        self._scopes = tuple(scopes)

    async def authenticate(self, request: Request) -> Principal:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise Unauthenticated("missing bearer token")
        digest = _digest(token.strip())
        if not any(hmac.compare_digest(digest, known) for known in self._digests):
            raise Unauthenticated("invalid token")
        return Principal(
            subject=f"token:{digest.hex()[:16]}",
            scopes=frozenset(self._scopes),
            kind="token",
        )


class KeyAuthenticator:
    """Mode `token`: a key created through the API, with its own name, rights and life.

    The subject is the key id, not the secret: renaming a key or rotating its secret leaves
    the sessions it started where they were (ADR-0041). A revoked or expired key fails the
    same way an unknown one does - the caller gets a 401 and asks for a new key.
    """

    def __init__(self, store: KeyStoreLike) -> None:
        self._store = store

    async def authenticate(self, request: Request) -> Principal:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise Unauthenticated("missing bearer token")
        record = await self._store.by_digest(digest_of(token.strip()))
        if record is None:
            raise Unauthenticated("invalid token")
        if not record.is_live(datetime.now(UTC)):
            raise Unauthenticated("key is revoked or expired")
        return Principal(
            subject=record.subject,
            scopes=frozenset(record.scopes),
            kind="token",
        )


class CompositeAuthenticator:
    """The deployment file first, then the managed keys: either may open the door."""

    def __init__(self, parts: Sequence[Authenticator]) -> None:
        self._parts = tuple(parts)

    async def authenticate(self, request: Request) -> Principal:
        last: Unauthenticated | None = None
        for part in self._parts:
            try:
                return await part.authenticate(request)
            except Unauthenticated as exc:
                last = exc
        raise last or Unauthenticated("missing bearer token")


def build_authenticator(settings: AuthSettings, keys: KeyStoreLike | None = None) -> Authenticator:
    if settings.mode is AuthMode.off:
        return LocalAuthenticator()
    parts: list[Authenticator] = [BearerAuthenticator(settings.load_digests(), settings.scopes)]
    if keys is not None:
        parts.append(KeyAuthenticator(keys))
    return parts[0] if len(parts) == 1 else CompositeAuthenticator(parts)


def principal_of(request: Request) -> Principal:
    """Dependency for handlers: the principal the guard already verified."""
    principal = getattr(request.state, "principal", None)
    if not isinstance(principal, Principal):
        raise Unauthenticated("request is not authenticated")
    return principal


def _digest(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


__all__ = [
    "DEFAULT_SCOPES",
    "KEYS_FILE_ENV",
    "MODE_ENV",
    "SCOPES_ENV",
    "TOKENS_FILE_ENV",
    "AuthMode",
    "AuthSettings",
    "Authenticator",
    "BearerAuthenticator",
    "CompositeAuthenticator",
    "KeyAuthenticator",
    "LocalAuthenticator",
    "build_authenticator",
    "principal_of",
]
