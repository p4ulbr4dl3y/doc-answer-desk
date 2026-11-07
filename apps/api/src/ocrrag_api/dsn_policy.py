"""A database password that shipped with the examples is not a secret (F-01).

`.env.example`, `configs/pipeline/production.yaml.example` and the DSN fallbacks of the
state backends all once said `ocrrag:ocrrag`. That is fine for a laptop and a disaster for
a deployment: Postgres holds the corpus, the key digests and the session journal, and a
password everybody can read in the repository protects none of it.

The rule is the one `AuthSettings.check_bind` already applies to authentication
(ADR-0021, ADR-0074 §2): a configuration mistake refuses to start instead of waiting to be
discovered. A server that only answers loopback is exempt, because there the bind address
is the trust boundary; anything else has to carry a password that is not the shipped one,
or the operator has to say out loud that it does.

The password itself is never logged and never named in the error: the message says which
source is weak and how to fix it.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Final
from urllib.parse import unquote, urlsplit

from ocrrag_core import ConfigError

ALLOW_ENV: Final[str] = "OCRAG_ALLOW_INSECURE_DB_PASSWORD"
# Every DSN the process may be given, by the environment variable that carries it.
DSN_ENVS: Final[tuple[str, ...]] = (
    "OCRAG_STORE_DSN",
    "OCRAG_SESSIONS_DSN",
    "OCRAG_KEYS_DSN",
    "OCRAG_BLOBS_DSN",
    "OCRAG_JOBS_DSN",
)
# Backend selectors whose `pg` value means the DSN above is actually used. A code default
# is a development convenience, and a deployment that is reachable from the network has to
# name its own database instead of inheriting one (ADR-0074 §2).
BACKEND_ENVS: Final[tuple[tuple[str, str, str], ...]] = (
    ("OCRAG_SESSIONS_BACKEND", "pg", "OCRAG_SESSIONS_DSN"),
    ("OCRAG_KEYS_BACKEND", "pg", "OCRAG_KEYS_DSN"),
    ("OCRAG_BLOBS", "pg", "OCRAG_BLOBS_DSN"),
    ("OCRAG_JOBS_BACKEND", "pg", "OCRAG_JOBS_DSN"),
)
MIN_PASSWORD_CHARS: Final[int] = 8
# Passwords that are public by construction: they are printed in this repository, in the
# images built from it and in every quick-start somebody followed.
WELL_KNOWN_PASSWORDS: Final[frozenset[str]] = frozenset(
    {
        "ocrrag",
        "postgres",
        "postgresql",
        "pgvector",
        "admin",
        "root",
        "password",
        "secret",
        "changeme",
        "change_me",
    }
)
# A DSN in a spec is a quoted scalar; the scheme is what makes it recognisable.
_DSN_RE: Final[re.Pattern[str]] = re.compile(r"postgres(?:ql)?://[^\s\"']+")


def assert_databases_are_not_public_secrets(
    host: str,
    spec_path: str | Path | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> None:
    """Refuse to serve a non-loopback address with a password the repository ships.

    `env` is a test seam; production reads the process environment. Only the five DSN
    variables and the spec are inspected: a deployment that keeps its database settings
    somewhere else has already left the path this check can see, and `check_bind` plus the
    operator's own discipline are what covers it.
    """
    values = os.environ if env is None else env
    if _is_loopback(host):
        return
    allow = values.get(ALLOW_ENV, "").strip()
    if allow == "1":
        return
    if allow:
        raise ConfigError(f"{ALLOW_ENV} must be exactly '1' to accept a weak database password")

    for backend, wanted, dsn_env in BACKEND_ENVS:
        if (
            values.get(backend, "").strip().lower() == wanted
            and not values.get(dsn_env, "").strip()
        ):
            raise ConfigError(
                f"{backend}={wanted} needs an explicit {dsn_env} when the API serves "
                f"{host!r}: the built-in default points at the development database with "
                f"the example credentials."
            )

    # Only credentials used by active backends are judged. Compose can expose a DSN
    # variable for an optional backend that remains in file/jsonl mode; that credential is
    # not a connection path until the backend selector opts in.
    sources: list[tuple[str, str]] = []
    store_dsn = values.get("OCRAG_STORE_DSN", "").strip()
    if store_dsn:
        sources.append(("OCRAG_STORE_DSN", store_dsn))
    for backend, wanted, dsn_env in BACKEND_ENVS:
        dsn = values.get(dsn_env, "").strip()
        if values.get(backend, "").strip().lower() == wanted and dsn:
            sources.append((dsn_env, dsn))

    if spec_path is not None:
        spec_sources = tuple(_spec_dsns(spec_path))
        spec_text = _read_spec(spec_path)
        uses_pgvector = re.search(r"\bplugin\s*:\s*pgvector\b", spec_text) is not None
        if uses_pgvector and not store_dsn and not spec_sources:
            raise ConfigError(
                "a pgvector store on a non-loopback bind needs an explicit OCRAG_STORE_DSN "
                "or a DSN in the store stage of the pipeline spec"
            )
        if not store_dsn:
            sources.extend(spec_sources)

    for source, dsn in sources:
        reason = _weak_password_reason(dsn)
        if reason is not None:
            raise ConfigError(
                f"{source} carries a database password that is {reason}: set a password of "
                f"your own (at least {MIN_PASSWORD_CHARS} characters, not the user name) in "
                f"the environment and in the store stage of the spec. A deployment that "
                f"really means to keep the example password on a non-loopback address sets "
                f"{ALLOW_ENV}=1 and accepts the risk in writing."
            )


def _weak_password_reason(dsn: str) -> str | None:
    """Why this DSN's password is not a secret, or `None` when it is one."""
    try:
        parts = urlsplit(dsn.strip())
    except ValueError:
        # An unparsable DSN fails on its own terms when the backend opens it; a startup
        # check that guesses wrong about syntax would only add a confusing second error.
        return None
    if not parts.username and not parts.password:
        # Peer authentication or a `.pgpass` file: the credentials are not in the DSN, so
        # there is nothing here to judge.
        return None
    password = unquote(parts.password or "")
    if not password:
        return "empty"
    if password == unquote(parts.username or ""):
        return "the same as the user name"
    if password.lower() in WELL_KNOWN_PASSWORDS:
        return "one of the passwords this repository ships as an example"
    if len(password) < MIN_PASSWORD_CHARS:
        return f"shorter than {MIN_PASSWORD_CHARS} characters"
    return None


def _spec_dsns(spec_path: str | Path) -> Iterable[tuple[str, str]]:
    """Every DSN written in a pipeline spec, named by the file they came from.

    Read as text, not parsed as YAML: the apps layer does not depend on a YAML library and
    the spec is data anyway (ADR-0056). A DSN is recognizable by its scheme, which is the
    only part of the spec this check has an opinion about. A missing file is not an error
    here - building the pipeline reports that, with a better message.
    """
    path = Path(spec_path)
    text = _read_spec(path)
    return tuple((str(path), match) for match in _DSN_RE.findall(text))


def _read_spec(spec_path: str | Path) -> str:
    """Read a pipeline spec without depending on a YAML parser."""
    try:
        return Path(spec_path).read_text(encoding="utf-8")
    except OSError:
        return ""


def _is_loopback(host: str) -> bool:
    """The same notion of private that `AuthSettings.check_bind` uses."""
    return host.strip().lower() in {"127.0.0.1", "::1", "localhost", ""}


__all__: Sequence[str] = (
    "ALLOW_ENV",
    "BACKEND_ENVS",
    "DSN_ENVS",
    "MIN_PASSWORD_CHARS",
    "WELL_KNOWN_PASSWORDS",
    "assert_databases_are_not_public_secrets",
)
