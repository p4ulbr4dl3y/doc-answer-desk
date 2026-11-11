"""Explicit, minimal user reports, independent of session contents."""

from __future__ import annotations

from datetime import UTC
from typing import Any, Literal

from ocrrag_core import ConfigError, StoreUnavailable
from ocrrag_session_pg import PgSessionLog
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool
from pydantic import Field, field_validator

from .models import ServiceModel
from .principal import Principal


class ErrorReportRequest(ServiceModel):
    category: Literal["network", "server", "client"]
    status: int | None = Field(default=None, ge=100, le=599)
    request_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{16}$")
    comment: str = Field(default="", max_length=2000)
    consent: Literal[True]

    @field_validator("consent", mode="before")
    @classmethod
    def explicit_consent(cls, value: object) -> object:
        if value is not True:
            raise ValueError("explicit consent is required")
        return value


class ErrorReport(ServiceModel):
    id: int
    category: Literal["network", "server", "client"]
    status: int | None
    request_id: str | None
    comment: str
    created_at: str


class ErrorReportPage(ServiceModel):
    items: tuple[ErrorReport, ...]
    next_before: int | None = None


class ErrorReports:
    """Reports carry no session link: deleting a dialogue does not delete them."""

    def __init__(self, log: object) -> None:
        if not isinstance(log, PgSessionLog):
            raise StoreUnavailable("error reports require the PostgreSQL session backend")
        self._log = log

    async def _pool(self) -> AsyncConnectionPool[AsyncConnection[Any]]:
        pool = await self._log._ready_pool()
        async with pool.connection() as conn:
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext('ocrrag:schema'))")
            await conn.execute("""CREATE TABLE IF NOT EXISTS error_reports (
                id bigserial PRIMARY KEY,
                category text NOT NULL,
                status integer,
                request_id text,
                comment text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now()
            )""")
        return pool

    async def submit(self, principal: Principal, data: ErrorReportRequest) -> ErrorReport:
        principal.require("ask")
        pool = await self._pool()
        async with pool.connection() as conn:
            cursor = await conn.execute(
                """INSERT INTO error_reports (category, status, request_id, comment)
                   VALUES (%s, %s, %s, %s)
                   RETURNING id, category, status, request_id, comment, created_at""",
                (data.category, data.status, data.request_id, data.comment),
            )
            row = await cursor.fetchone()
            if row is None:
                raise RuntimeError("error report insert returned no row")
            return self._record(row)

    async def list(
        self, principal: Principal, *, limit: int, before: int | None
    ) -> ErrorReportPage:
        principal.require("feedback:read")
        if not 1 <= limit <= 100 or (before is not None and before < 1):
            raise ConfigError("invalid error report page")
        pool = await self._pool()
        async with pool.connection() as conn:
            cursor = await conn.execute(
                """SELECT id, category, status, request_id, comment, created_at FROM error_reports
                   WHERE (%s::bigint IS NULL OR id < %s) ORDER BY id DESC LIMIT %s""",
                (before, before, limit + 1),
            )
            rows = await cursor.fetchall()
        items = tuple(self._record(row) for row in rows[:limit])
        return ErrorReportPage(items=items, next_before=items[-1].id if len(rows) > limit else None)

    async def delete(self, principal: Principal, report_id: int) -> None:
        principal.require("feedback:read")
        pool = await self._pool()
        async with pool.connection() as conn:
            await conn.execute("DELETE FROM error_reports WHERE id = %s", (report_id,))

    @staticmethod
    def _record(row: dict[str, Any]) -> ErrorReport:
        return ErrorReport(**{**row, "created_at": row["created_at"].astimezone(UTC).isoformat()})
