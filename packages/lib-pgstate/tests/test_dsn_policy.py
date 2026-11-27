"""A database password the repository prints is not a secret (F-01, ADR-0074 §2).

The rule under test is the refusal, not the message: a server that answers the network
starts only with credentials its operator chose. Loopback stays exempt, because there the
bind address is the trust boundary - the same reasoning `AuthSettings.check_bind` uses.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from ocrrag_core import ConfigError
from ocrrag_lib_pgstate.dsn_policy import (
    ALLOW_ENV,
    MIN_PASSWORD_CHARS,
    assert_databases_are_not_public_secrets,
)

STRONG = "postgresql://ocrrag:s0mething-nobody-shipped@db:5432/ocrrag"
EXPOSED = "0.0.0.0"

SPEC = """
version: "2"
corpus: docs
stages:
  - {port: store, plugin: pgvector, config: {dsn: "%s", dim: 1024}}
"""


def _spec(tmp_path: Path, dsn: str) -> Path:
    path = tmp_path / "pipeline.yaml"
    path.write_text(SPEC % dsn, encoding="utf-8")
    return path


def test_loopback_is_exempt(tmp_path: Path) -> None:
    """`127.0.0.1` is the development default: the check must not make it unusable."""
    assert_databases_are_not_public_secrets(
        "127.0.0.1",
        _spec(tmp_path, "postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag"),
        env={
            "OCRAG_KEYS_BACKEND": "pg",
            "OCRAG_KEYS_DSN": "postgresql://ocrrag:ocrrag@db:5432/ocrrag",
        },
    )


def test_a_shipped_password_in_the_environment_is_refused() -> None:
    with pytest.raises(ConfigError, match="OCRAG_KEYS_DSN"):
        assert_databases_are_not_public_secrets(
            EXPOSED,
            env={
                "OCRAG_KEYS_BACKEND": "pg",
                "OCRAG_KEYS_DSN": "postgresql://ocrrag:ocrrag@db:5432/ocrrag",
            },
        )


def test_a_password_that_equals_the_user_name_is_refused() -> None:
    with pytest.raises(ConfigError, match="user name"):
        assert_databases_are_not_public_secrets(
            EXPOSED,
            env={
                "OCRAG_JOBS_BACKEND": "pg",
                "OCRAG_JOBS_DSN": "postgresql://team:team@db:5432/ocrrag",
            },
        )


def test_a_short_password_is_refused() -> None:
    with pytest.raises(ConfigError, match=str(MIN_PASSWORD_CHARS)):
        assert_databases_are_not_public_secrets(
            EXPOSED,
            env={"OCRAG_BLOBS": "pg", "OCRAG_BLOBS_DSN": "postgresql://ocrrag:x7@db:5432/ocrrag"},
        )


def test_an_empty_password_is_refused() -> None:
    with pytest.raises(ConfigError, match="empty"):
        assert_databases_are_not_public_secrets(
            EXPOSED,
            env={
                "OCRAG_SESSIONS_BACKEND": "pg",
                "OCRAG_SESSIONS_DSN": "postgresql://ocrrag@db:5432/ocrrag",
            },
        )


def test_a_chosen_password_is_accepted() -> None:
    assert_databases_are_not_public_secrets(
        EXPOSED, env={"OCRAG_KEYS_BACKEND": "pg", "OCRAG_KEYS_DSN": STRONG}
    )


def test_the_store_dsn_can_be_supplied_outside_the_pipeline_spec(tmp_path: Path) -> None:
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(
        'version: "2"\ncorpus: docs\nstages:\n'
        "  - {port: store, plugin: pgvector, config: {dim: 1024}}\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="OCRAG_STORE_DSN"):
        assert_databases_are_not_public_secrets(EXPOSED, spec, env={})

    assert_databases_are_not_public_secrets(EXPOSED, spec, env={"OCRAG_STORE_DSN": STRONG})


def test_a_weak_store_environment_dsn_is_refused(tmp_path: Path) -> None:
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(
        'version: "2"\ncorpus: docs\nstages:\n'
        "  - {port: store, plugin: pgvector, config: {dim: 1024}}\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="OCRAG_STORE_DSN"):
        assert_databases_are_not_public_secrets(
            EXPOSED, spec, env={"OCRAG_STORE_DSN": "postgresql://ocrrag:ocrrag@db:5432/ocrrag"}
        )


def test_the_store_dsn_is_read_from_the_spec(tmp_path: Path) -> None:
    """The store is the one backend whose DSN lives in the spec, and the spec is what the
    production deployment actually mounts."""
    weak = _spec(tmp_path, "postgresql://ocrrag:ocrrag@db:5432/ocrrag")
    with pytest.raises(ConfigError, match=re.escape(str(weak))):
        assert_databases_are_not_public_secrets(EXPOSED, weak, env={})

    assert_databases_are_not_public_secrets(EXPOSED, _spec(tmp_path, STRONG), env={})


def test_a_pg_backend_must_name_its_database() -> None:
    """The code defaults are a development convenience: a deployment that is reachable
    from the network has to say which database it means."""
    with pytest.raises(ConfigError, match="OCRAG_KEYS_DSN"):
        assert_databases_are_not_public_secrets(EXPOSED, env={"OCRAG_KEYS_BACKEND": "pg"})


def test_a_file_backend_needs_no_dsn() -> None:
    assert_databases_are_not_public_secrets(EXPOSED, env={"OCRAG_KEYS_BACKEND": "file"})


def test_the_operator_may_accept_the_risk_in_writing() -> None:
    assert_databases_are_not_public_secrets(
        EXPOSED,
        env={
            "OCRAG_KEYS_BACKEND": "pg",
            "OCRAG_KEYS_DSN": "postgresql://ocrrag:ocrrag@db:5432/ocrrag",
            ALLOW_ENV: "1",
        },
    )


def test_a_half_written_override_is_not_an_override() -> None:
    with pytest.raises(ConfigError, match=ALLOW_ENV):
        assert_databases_are_not_public_secrets(
            EXPOSED,
            env={
                "OCRAG_KEYS_BACKEND": "pg",
                "OCRAG_KEYS_DSN": "postgresql://ocrrag:ocrrag@db:5432/ocrrag",
                ALLOW_ENV: "yes",
            },
        )


def test_credentials_outside_the_dsn_are_left_alone() -> None:
    """Peer authentication and `.pgpass` keep the password out of the connection string;
    there is nothing here to judge, and guessing would break working deployments."""
    assert_databases_are_not_public_secrets(
        EXPOSED, env={"OCRAG_KEYS_BACKEND": "pg", "OCRAG_KEYS_DSN": "postgresql://db:5432/ocrrag"}
    )


def test_the_error_never_prints_the_password() -> None:
    dsn = "postgresql://ocrrag:short@db:5432/ocrrag"
    with pytest.raises(ConfigError) as refusal:
        assert_databases_are_not_public_secrets(
            EXPOSED, env={"OCRAG_KEYS_BACKEND": "pg", "OCRAG_KEYS_DSN": dsn}
        )

    assert "short" not in str(refusal.value)
