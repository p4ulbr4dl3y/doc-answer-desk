"""Key administration routes: list, mint, rotate, revoke and audit (ADR-0041)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from litestar import delete, get, patch, post
from litestar.datastructures import State
from litestar.di import NamedDependency
from litestar.params import FromPath, JSONBody, Parameter
from ocrrag_services import Principal

from ..keys import ADMIN_SCOPE, KeyInvalid, KeyRecord
from ..openapi import KEY_ERRORS
from ..schemas import (
    AuditEventResponse,
    CreatedKeyResponse,
    CreateKeyRequest,
    KeyAuditResponse,
    KeysResponse,
    KeyUsageResponse,
    KeyView,
    UpdateKeyRequest,
)

# A key id is minted here (`token_hex(8)`), so the path only has to reject what cannot be one.
KeyId = Annotated[str, FromPath[str], Parameter(min_length=8, max_length=64)]


def _key_view(record: KeyRecord, now: datetime) -> KeyView:
    return KeyView(
        id=record.id,
        name=record.name,
        hint=record.hint,
        scopes=record.scopes,
        status=record.status_at(now),
        created_at=record.created_at,
        created_by=record.created_by,
        expires_at=record.expires_at,
        revoked_at=record.revoked_at,
        last_used_at=record.last_used_at,
        usage=KeyUsageResponse(**record.usage.model_dump()),
    )


@get("/keys", responses=KEY_ERRORS)
async def list_keys(state: State, principal: NamedDependency[Principal]) -> KeysResponse:
    """Every key, and the count an administrator acts on: live and unused for a month."""
    principal.require(ADMIN_SCOPE)
    now = datetime.now(UTC)
    return KeysResponse(
        keys=tuple(_key_view(record, now) for record in await state.keyring.list()),
        stale=len(await state.keyring.stale()),
    )


@get("/keys/{key_id:str}", responses=KEY_ERRORS)
async def get_key(key_id: KeyId, state: State, principal: NamedDependency[Principal]) -> KeyView:
    """One key. Still no secret: the caller may be looking at a colleague's key."""
    principal.require(ADMIN_SCOPE)
    return _key_view(await state.keyring.get(key_id), datetime.now(UTC))


@post("/keys", status_code=201, responses=KEY_ERRORS)
async def create_key(
    data: JSONBody[CreateKeyRequest], state: State, principal: NamedDependency[Principal]
) -> CreatedKeyResponse:
    """Mint a key. The secret is generated here, shown once, and never stored in readable form."""
    principal.require(ADMIN_SCOPE)
    created = await state.keyring.create(
        name=data.name,
        scopes=data.scopes,
        expires_at=data.expires_at,
        actor=principal.subject,
    )
    return CreatedKeyResponse(key=_key_view(created.key, datetime.now(UTC)), secret=created.secret)


@patch("/keys/{key_id:str}", responses=KEY_ERRORS)
async def update_key(
    key_id: KeyId,
    data: JSONBody[UpdateKeyRequest],
    state: State,
    principal: NamedDependency[Principal],
) -> KeyView:
    """Rename, re-scope or re-date a key. The secret and the id are not part of the request."""
    principal.require(ADMIN_SCOPE)
    sent = data.model_fields_set
    if "name" in sent and not data.name:
        raise KeyInvalid("a key needs a name")
    if "scopes" in sent and not data.scopes:
        raise KeyInvalid("a key needs at least one scope")
    record = await state.keyring.update(
        key_id,
        actor=principal.subject,
        name=data.name,
        scopes=data.scopes,
        expires_at=data.expires_at,
        # `"expires_at": null` is an answer ("never"), an absent field is a question not asked.
        clear_expiry="expires_at" in sent and data.expires_at is None,
    )
    return _key_view(record, datetime.now(UTC))


@post("/keys/{key_id:str}/rotate", status_code=201, responses=KEY_ERRORS)
async def rotate_key(
    key_id: KeyId, state: State, principal: NamedDependency[Principal]
) -> CreatedKeyResponse:
    """A new secret for the same key: same id, so the dialogues it started stay put."""
    principal.require(ADMIN_SCOPE)
    created = await state.keyring.rotate(key_id, actor=principal.subject)
    return CreatedKeyResponse(key=_key_view(created.key, datetime.now(UTC)), secret=created.secret)


@delete("/keys/{key_id:str}", status_code=204, responses=KEY_ERRORS)
async def revoke_key(key_id: KeyId, state: State, principal: NamedDependency[Principal]) -> None:
    """Revoke, not delete: the audit log and the dialogues keep naming a key that existed."""
    principal.require(ADMIN_SCOPE)
    await state.keyring.revoke(key_id, actor=principal.subject)
    return None


@get("/keys/audit", responses=KEY_ERRORS)
async def key_audit(state: State, principal: NamedDependency[Principal]) -> KeyAuditResponse:
    """Who did what to which key, newest first, append-only: no endpoint empties it."""
    principal.require(ADMIN_SCOPE)
    events = await state.keyring.audit()
    return KeyAuditResponse(
        events=tuple(
            AuditEventResponse(
                at=event.at,
                actor=event.actor,
                action=event.action,
                key_id=event.key_id,
                name=event.name,
                detail=event.detail,
            )
            for event in events
        )
    )
