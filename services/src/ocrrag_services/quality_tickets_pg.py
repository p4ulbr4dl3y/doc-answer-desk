"""PostgreSQL-backed store for Quality Service tickets, sharing `PgSessionLog`'s pool."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from ocrrag_session_pg import PgSessionLog
from psycopg import AsyncConnection
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from .quality_tickets_models import (
    EmailDelivery,
    QualityTicket,
    QualityTicketNotFound,
    QualityTicketPage,
    TicketAlreadyResolved,
    TicketStatus,
    sequence_of,
)


class PgQualityTicketStore:
    """Cluster-shared ticket storage in Postgres `state.quality_tickets`.

    Uses a Postgres sequence for monotonic `№СК-…` numbers across replicas and row-level
    locks (`FOR UPDATE`) when committing a resolution so concurrent specialist clicks
    cannot publish two rulings for one ticket.
    """

    def __init__(self, log: PgSessionLog) -> None:
        self._log = log

    async def _pool(self) -> AsyncConnectionPool[AsyncConnection[Any]]:
        pool = await self._log._ready_pool()
        async with pool.connection() as conn:
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext('ocrrag:schema'))")
            await conn.execute("CREATE SEQUENCE IF NOT EXISTS quality_ticket_seq START 1")
            await conn.execute(
                """CREATE TABLE IF NOT EXISTS quality_tickets (
                    id          text PRIMARY KEY,
                    seq_num     bigint NOT NULL UNIQUE,
                    number      text NOT NULL UNIQUE,
                    status      text NOT NULL,
                    created_by  text NOT NULL,
                    payload     jsonb NOT NULL,
                    created_at  timestamptz NOT NULL DEFAULT now(),
                    updated_at  timestamptz NOT NULL DEFAULT now()
                )"""
            )
            await conn.execute(
                "CREATE INDEX IF NOT EXISTS quality_tickets_status_seq "
                "ON quality_tickets (status, seq_num DESC)"
            )
        return pool

    async def create_ticket(
        self,
        build_ticket: Callable[[int], QualityTicket],
        deliver: Callable[[QualityTicket], Awaitable[EmailDelivery]],
    ) -> QualityTicket:
        pool = await self._pool()
        async with pool.connection() as conn, conn.transaction():
            cursor = await conn.execute("SELECT nextval('quality_ticket_seq') AS seq")
            row = await cursor.fetchone()
            if row is None:
                raise RuntimeError("quality_ticket_seq returned no value")
            seq = int(row["seq"])
            ticket = build_ticket(seq)
            await conn.execute(
                """INSERT INTO quality_tickets (id, seq_num, number, status, created_by, payload)
                   VALUES (%s, %s, %s, %s, %s, %s)""",
                (
                    ticket.id,
                    seq,
                    ticket.number,
                    ticket.status,
                    ticket.created_by,
                    Jsonb(ticket.model_dump(mode="json")),
                ),
            )
        delivery = await deliver(ticket)
        if delivery != ticket.email_delivery:
            ticket = ticket.model_copy(update={"email_delivery": delivery})
            async with pool.connection() as conn:
                await conn.execute(
                    "UPDATE quality_tickets SET payload = %s, updated_at = now() WHERE id = %s",
                    (Jsonb(ticket.model_dump(mode="json")), ticket.id),
                )
        return ticket

    async def list_tickets(
        self,
        *,
        status: TicketStatus | None,
        limit: int,
    ) -> QualityTicketPage:
        pool = await self._pool()
        async with pool.connection() as conn:
            counts_cur = await conn.execute(
                """SELECT
                       count(*) FILTER (WHERE status = 'open') AS open_count,
                       count(*) FILTER (WHERE status = 'resolved') AS resolved_count
                   FROM quality_tickets"""
            )
            counts_row = await counts_cur.fetchone() or {"open_count": 0, "resolved_count": 0}
            cursor = await conn.execute(
                """SELECT payload FROM quality_tickets
                   WHERE (%s::text IS NULL OR status = %s)
                   ORDER BY seq_num DESC
                   LIMIT %s""",
                (status, status, limit),
            )
            rows = await cursor.fetchall()
        items = tuple(QualityTicket.model_validate(row["payload"]) for row in rows)
        return QualityTicketPage(
            items=items,
            open_count=int(counts_row["open_count"]),
            resolved_count=int(counts_row["resolved_count"]),
        )

    async def get_ticket(self, ticket_id: str) -> QualityTicket:
        norm = ticket_id.strip().lower()
        pool = await self._pool()
        async with pool.connection() as conn:
            cursor = await conn.execute(
                "SELECT payload FROM quality_tickets WHERE lower(id) = %s OR lower(number) = %s",
                (norm, norm),
            )
            row = await cursor.fetchone()
        if row is None:
            raise QualityTicketNotFound(ticket_id)
        return QualityTicket.model_validate(row["payload"])

    async def check_open_for_resolve(self, ticket_id: str) -> QualityTicket:
        current = await self.get_ticket(ticket_id)
        if current.status == "resolved" and current.ruling_document_id:
            raise TicketAlreadyResolved(current.number)
        return current

    async def commit_resolved(self, updated: QualityTicket) -> QualityTicket:
        pool = await self._pool()
        async with pool.connection() as conn, conn.transaction():
            cursor = await conn.execute(
                "SELECT payload FROM quality_tickets WHERE id = %s FOR UPDATE",
                (updated.id,),
            )
            row = await cursor.fetchone()
            if row is not None:
                cand = QualityTicket.model_validate(row["payload"])
                if cand.status == "resolved" and cand.ruling_document_id:
                    raise TicketAlreadyResolved(cand.number)
                await conn.execute(
                    """UPDATE quality_tickets
                       SET status = %s, payload = %s, updated_at = now()
                       WHERE id = %s""",
                    (updated.status, Jsonb(updated.model_dump(mode="json")), updated.id),
                )
            else:
                await conn.execute(
                    """INSERT INTO quality_tickets
                           (id, seq_num, number, status, created_by, payload)
                       VALUES (%s, %s, %s, %s, %s, %s)""",
                    (
                        updated.id,
                        sequence_of(updated.id),
                        updated.number,
                        updated.status,
                        updated.created_by,
                        Jsonb(updated.model_dump(mode="json")),
                    ),
                )
        return updated

    async def list_resolved(self) -> list[QualityTicket]:
        pool = await self._pool()
        async with pool.connection() as conn:
            cursor = await conn.execute(
                "SELECT payload FROM quality_tickets WHERE status = 'resolved' ORDER BY seq_num ASC"
            )
            rows = await cursor.fetchall()
        return [QualityTicket.model_validate(row["payload"]) for row in rows]


__all__ = ["PgQualityTicketStore"]
