"""Who is asking: the only identity type the use-case layer understands.

Authentication belongs to the apps layer (ADR-0021): an adapter verifies a token and
produces a `Principal`. Services consume it as an explicit argument, so a use case
cannot run without an identity and a second app cannot invent a different policy.
The core stays stateless and never sees a user.
"""

from __future__ import annotations

from typing import Final, Literal

from .models import ServiceModel

Scope = str


class Unauthenticated(Exception):
    """No credentials, or they do not verify. The adapter answers 401."""


class Forbidden(Exception):
    """Credentials are valid but do not cover the operation. The adapter answers 403."""


class Principal(ServiceModel):
    """One caller: a stable subject and the scopes it may exercise."""

    subject: str
    scopes: frozenset[Scope] = frozenset()
    kind: Literal["local", "token"] = "local"

    def allows(self, scope: Scope) -> bool:
        return "*" in self.scopes or scope in self.scopes

    def require(self, scope: Scope) -> None:
        """Fail before any expensive work: scope is checked, not assumed."""
        if not self.allows(scope):
            raise Forbidden(f"subject {self.subject!r} lacks scope {scope!r}")

    def sees_every_session(self) -> bool:
        """The local process is the trust boundary: CLI and `off` mode see the journal."""
        return self.kind == "local"

    def is_corpus_admin(self) -> bool:
        """Whether this caller governs every document (ADR-0075: `corpus:admin`).

        Local carries `"*"`, so the CLI and `off` mode administer without a branch."""
        return self.allows("*") or self.allows("corpus:admin")


LOCAL_PRINCIPAL: Final[Principal] = Principal(
    subject="local",
    scopes=frozenset({"*"}),
    kind="local",
)


__all__ = ["LOCAL_PRINCIPAL", "Forbidden", "Principal", "Scope", "Unauthenticated"]
