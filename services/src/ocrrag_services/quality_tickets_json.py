"""Owner-only single-node JSON archive for Quality Service tickets.

Split out of `quality_tickets` (the service) the way `quality_tickets_pg` holds the
Postgres store: both expose the same five calls the service uses.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any

import anyio
from ocrrag_core import StoreUnavailable
from ocrrag_lib_fsutil import ensure_private_dir, write_private_text

from .quality_tickets_models import (
    EmailDelivery,
    QualityTicket,
    QualityTicketNotFound,
    QualityTicketPage,
    TicketAlreadyResolved,
    TicketStatus,
    sequence_of,
)


def _next_sequence(rows: Sequence[dict[str, Any]]) -> int:
    """One past the highest number ever issued, not the length of the list.

    `len(rows) + 1` was the first version and it re-numbered a ticket the moment one was
    dropped from the store: two different questions ended up as `№СК-0003`, and the number is
    what a person quotes on the phone.
    """
    return max((sequence_of(str(row.get("id", ""))) for row in rows), default=0) + 1


class JsonTicketStore:
    """Owner-only (`0600`/`0700`) single-node JSON archive for Quality Service tickets."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._store_path = root / "tickets.json"
        self._lock = anyio.Lock()

    def _load_sync(self) -> list[dict[str, Any]]:
        if not self._store_path.is_file():
            return []
        try:
            raw = json.loads(self._store_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            # A half-written store is not an empty one. Reading it as empty numbered the next
            # ticket `№СК-0001` over a record that still existed, and the overwrite that
            # followed — the resolve save — took the archive with it. A transient error is
            # the honest answer: the caller may retry, and nobody gets a duplicate number.
            raise StoreUnavailable(
                f"quality ticket store {self._store_path} is unreadable: {exc}"
            ) from exc
        if not isinstance(raw, list):
            raise StoreUnavailable(f"quality ticket store {self._store_path} is not a list")
        return raw

    def _save_sync(self, rows: list[dict[str, Any]]) -> None:
        ensure_private_dir(self._root)
        write_private_text(
            self._store_path,
            json.dumps(rows, ensure_ascii=False, indent=2) + "\n",
        )

    async def create_ticket(
        self,
        build_ticket: Callable[[int], QualityTicket],
        deliver: Callable[[QualityTicket], Awaitable[EmailDelivery]],
    ) -> QualityTicket:
        async with self._lock:
            rows = await anyio.to_thread.run_sync(self._load_sync)
            seq = _next_sequence(rows)
            ticket = build_ticket(seq)
            delivery = await deliver(ticket)
            if delivery != ticket.email_delivery:
                ticket = ticket.model_copy(update={"email_delivery": delivery})
            rows.append(ticket.model_dump(mode="json"))
            await anyio.to_thread.run_sync(self._save_sync, rows)
            return ticket

    async def list_tickets(
        self,
        *,
        status: TicketStatus | None,
        limit: int,
    ) -> QualityTicketPage:
        rows = await anyio.to_thread.run_sync(self._load_sync)
        parsed = [QualityTicket.model_validate(r) for r in reversed(rows)]
        open_count = sum(1 for t in parsed if t.status == "open")
        resolved_count = sum(1 for t in parsed if t.status == "resolved")
        filtered = [t for t in parsed if status is None or t.status == status][:limit]
        return QualityTicketPage(
            items=tuple(filtered),
            open_count=open_count,
            resolved_count=resolved_count,
        )

    async def get_ticket(self, ticket_id: str) -> QualityTicket:
        rows = await anyio.to_thread.run_sync(self._load_sync)
        norm = ticket_id.strip().lower()
        for raw in rows:
            ticket = QualityTicket.model_validate(raw)
            if ticket.id.lower() == norm or ticket.number.lower() == norm:
                return ticket
        raise QualityTicketNotFound(ticket_id)

    async def check_open_for_resolve(self, ticket_id: str) -> QualityTicket:
        norm = ticket_id.strip().lower()
        async with self._lock:
            rows = await anyio.to_thread.run_sync(self._load_sync)
            current: QualityTicket | None = None
            for raw in rows:
                cand = QualityTicket.model_validate(raw)
                if cand.id.lower() == norm or cand.number.lower() == norm:
                    current = cand
                    break
            if current is None:
                raise QualityTicketNotFound(ticket_id)
            if current.status == "resolved" and current.ruling_document_id:
                raise TicketAlreadyResolved(current.number)
            return current

    async def commit_resolved(self, updated: QualityTicket) -> QualityTicket:
        norm = updated.id.strip().lower()
        row = updated.model_dump(mode="json")
        async with self._lock:
            fresh = await anyio.to_thread.run_sync(self._load_sync)
            replaced = False
            for idx, raw in enumerate(fresh):
                cand = QualityTicket.model_validate(raw)
                if cand.id.lower() == norm or cand.number.lower() == norm:
                    if cand.status == "resolved" and cand.ruling_document_id:
                        raise TicketAlreadyResolved(cand.number)
                    fresh[idx] = row
                    replaced = True
                    break
            if not replaced:
                fresh.append(row)
            await anyio.to_thread.run_sync(self._save_sync, fresh)
        return updated

    async def list_resolved(self) -> list[QualityTicket]:
        rows = await anyio.to_thread.run_sync(self._load_sync)
        return [
            ticket
            for raw in rows
            if (ticket := QualityTicket.model_validate(raw)).status == "resolved"
        ]


__all__ = ["JsonTicketStore"]
