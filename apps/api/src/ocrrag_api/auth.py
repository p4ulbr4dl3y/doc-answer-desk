"""Authentication at the HTTP boundary (ADR-0021).

Secrets, tokens and HTTP status codes stay here: the core has no notion of a user and
`services` receives only a verified `Principal`. A token file is read once; only SHA-256
digests stay in memory, and comparisons are constant-time. Nothing in this module logs a
token or writes one into a response.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Final, Protocol

from litestar import Request
from ocrrag_core import ConfigError
from ocrrag_services import LOCAL_PRINCIPAL, Principal, Unauthenticated
from ocrrag_services.keys import (
    KEYS_FILE_ENV,
    KNOWN_SCOPES,
    KeyStoreLike,
    default_keys_path,
    digest_of,
)
from pydantic import BaseModel, ConfigDict, Field

from .versioning import canonical_path

MODE_ENV: Final = "OCRAG_AUTH"
TOKENS_FILE_ENV: Final = "OCRAG_AUTH_TOKENS_FILE"
# `KEYS_FILE_ENV` comes from the keys package: the keys file holds credentials and an audit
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
log = logging.getLogger(__name__)
RFC3339 = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")

DEFAULT_SCOPES: Final[tuple[str, ...]] = (
    "ask",
    "search",
    "ingest",
    "sessions:read",
    "sessions:write",
)


@dataclass(frozen=True, slots=True)
class TokenCredential:
    digest: bytes
    expires_at: datetime | None = None
    scopes: tuple[str, ...] | None = None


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

    def load_digests(self) -> tuple[TokenCredential, ...]:
        """Read legacy token lines and optional ``expires``/``scopes`` attributes.

        Only digests remain in memory. A plain token is intentionally still valid for
        backwards compatibility; metadata is opt-in per line.
        """
        if self.tokens_file is None:
            raise ConfigError(f"{MODE_ENV}=token requires {TOKENS_FILE_ENV}")
        try:
            lines = self.tokens_file.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            raise ConfigError(f"cannot read {TOKENS_FILE_ENV} {self.tokens_file}: {exc}") from exc
        credentials: list[TokenCredential] = []
        for number, raw in enumerate(lines, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            fields = line.split()
            if len(fields) > 3:
                raise ConfigError(f"{TOKENS_FILE_ENV} line {number} has too many fields")
            attrs: dict[str, str] = {}
            for field in fields[1:]:
                name, separator, value = field.partition("=")
                if not separator or not value or name not in {"expires", "scopes"} or name in attrs:
                    raise ConfigError(f"{TOKENS_FILE_ENV} line {number} has invalid metadata")
                attrs[name] = value
            expires_at: datetime | None = None
            if "expires" in attrs:
                if not RFC3339.fullmatch(attrs["expires"]):
                    raise ConfigError(
                        f"{TOKENS_FILE_ENV} line {number} has invalid expires timestamp"
                    )
                try:
                    expires_at = datetime.fromisoformat(attrs["expires"].replace("Z", "+00:00"))
                except ValueError as exc:
                    raise ConfigError(
                        f"{TOKENS_FILE_ENV} line {number} has invalid expires timestamp"
                    ) from exc
                if expires_at.tzinfo is None or expires_at.utcoffset() is None:
                    raise ConfigError(
                        f"{TOKENS_FILE_ENV} line {number} expires must include a timezone"
                    )
            scopes: tuple[str, ...] | None = None
            if "scopes" in attrs:
                scopes = tuple(
                    dict.fromkeys(
                        part.strip() for part in attrs["scopes"].split(",") if part.strip()
                    )
                )
                if not scopes:
                    raise ConfigError(f"{TOKENS_FILE_ENV} line {number} scopes cannot be empty")
                unknown = [scope for scope in scopes if scope not in KNOWN_SCOPES]
                if unknown:
                    raise ConfigError(
                        f"{TOKENS_FILE_ENV} line {number} has unknown scopes: {', '.join(unknown)}"
                    )
            credentials.append(TokenCredential(_digest(fields[0]), expires_at, scopes))
        if not credentials:
            raise ConfigError(f"{TOKENS_FILE_ENV} {self.tokens_file} has no tokens")
        return tuple(credentials)


class Authenticator(Protocol):
    """One request in, one principal out, or ``Unauthenticated``."""

    async def authenticate(self, request: Request) -> Principal: ...

    async def authenticate_token(self, token: str, request: Request) -> Principal: ...


class LocalAuthenticator:
    """Mode `off`: the loopback caller is the trust boundary, same as the CLI."""

    async def authenticate(self, request: Request) -> Principal:
        return LOCAL_PRINCIPAL

    async def authenticate_token(self, token: str, request: Request) -> Principal:
        raise Unauthenticated("token authentication is disabled")


class BearerAuthenticator:
    """Mode `token`: per-token lifetime and optional scopes, with legacy defaults."""

    def __init__(self, credentials: Sequence[TokenCredential], scopes: Sequence[str]) -> None:
        self._credentials = tuple(credentials)
        self._default_scopes = tuple(scopes)

    async def authenticate(self, request: Request) -> Principal:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise Unauthenticated("missing bearer token")
        return await self.authenticate_token(token.strip(), request)

    async def authenticate_token(self, token: str, request: Request) -> Principal:
        digest = _digest(token.strip())
        match: TokenCredential | None = None
        for credential in self._credentials:
            if hmac.compare_digest(digest, credential.digest):
                match = credential
        if match is None:
            raise Unauthenticated("invalid token")
        request.state.auth_expires_at = match.expires_at
        if match.expires_at is not None and match.expires_at <= datetime.now(UTC):
            # An audit-quality log entry contains a one-way fingerprint, never the secret.
            log.warning(
                "authentication refused: expired bootstrap token fingerprint=%s", digest.hex()[:16]
            )
            raise Unauthenticated("token is expired")
        return Principal(
            subject=f"token:{digest.hex()[:16]}",
            scopes=frozenset(match.scopes if match.scopes is not None else self._default_scopes),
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
        return await self.authenticate_token(token.strip(), request)

    async def authenticate_token(self, token: str, request: Request) -> Principal:
        record = await self._store.by_digest(digest_of(token.strip()))
        if record is None:
            raise Unauthenticated("invalid token")
        # Record the managed key before checking life so the 401 path can increment the
        # refusal counter without turning that best-effort metric into an auth decision.
        request.state.key_id = record.id
        request.state.auth_expires_at = record.expires_at
        if not record.is_live(datetime.now(UTC)):
            log.warning(
                "authentication refused: managed key is %s key_id=%s",
                record.status_at(datetime.now(UTC)),
                record.id,
            )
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
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise Unauthenticated("missing bearer token")
        return await self.authenticate_token(token.strip(), request)

    async def authenticate_token(self, token: str, request: Request) -> Principal:
        last: Unauthenticated | None = None
        for part in self._parts:
            try:
                return await part.authenticate_token(token, request)
            except Unauthenticated as exc:
                last = exc
        raise last or Unauthenticated("invalid token")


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


# The two probes answer without a token, in both spellings: a load balancer's target path
# is infrastructure and cannot follow a release note.
PROBES: Final[tuple[str, ...]] = ("/healthz", "/readyz")
# `/info` describes the deployment: corpus name, namespace, index fingerprint and the
# plugin names behind it. That is a useful fingerprint for an attacker and no use at all
# to a load balancer, so it is a probe only where the whole server is loopback-private
# (F-07, ADR-0074 §2). In token mode it is an authenticated route like any other.
OPERATOR_PROBES: Final[tuple[str, ...]] = ("/info",)


def public_paths(*, auth_off: bool) -> frozenset[str]:
    """The paths that answer without a token, in both spellings.

    Fail-closed stays the construction: a new route is closed unless it is named here, and
    the only thing `auth_off` adds is the operator view of a server that is private by
    bind address anyway (`AuthSettings.check_bind` refuses `off` on a non-loopback host).
    """
    probes = (*PROBES, *(OPERATOR_PROBES if auth_off else ()))
    browser_auth = ("/auth/csrf", "/auth/refresh", "/auth/logout")
    public = (*probes, *browser_auth)
    return frozenset({*public, *(canonical_path(path) for path in public)})


def _digest(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


__all__ = [
    "DEFAULT_SCOPES",
    "KEYS_FILE_ENV",
    "MODE_ENV",
    "OPERATOR_PROBES",
    "PROBES",
    "SCOPES_ENV",
    "TOKENS_FILE_ENV",
    "AuthMode",
    "AuthSettings",
    "Authenticator",
    "BearerAuthenticator",
    "CompositeAuthenticator",
    "KeyAuthenticator",
    "LocalAuthenticator",
    "TokenCredential",
    "build_authenticator",
    "principal_of",
    "public_paths",
]
