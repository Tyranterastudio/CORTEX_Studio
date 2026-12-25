import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select, tuple_

from tyrantera.audit.models import AuditEvent
from tyrantera.core.db import SessionDep
from tyrantera.core.pagination import decode_cursor, encode_cursor
from tyrantera.identity.access import Access, Permission, require
from tyrantera.identity.models import User

router = APIRouter(prefix="/v1/workspaces/{workspace_id}/audit-events", tags=["audit"])


class AuditEventOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    actor_name: str
    action: str
    target_type: str
    target_id: uuid.UUID
    target_label: str
    details: dict[str, Any]


class AuditPage(BaseModel):
    items: list[AuditEventOut]
    next_cursor: str | None


@router.get("")
async def list_audit_events(
    access: Annotated[Access, Depends(require(Permission.audit_read))],
    session: SessionDep,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> AuditPage:
    query = (
        select(AuditEvent, User.name)
        .join(User, User.id == AuditEvent.actor_id)
        .where(AuditEvent.workspace_id == access.workspace.id)
        .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
        .limit(limit + 1)
    )
    if cursor:
        query = query.where(tuple_(AuditEvent.created_at, AuditEvent.id) < decode_cursor(cursor))
    rows = (await session.execute(query)).all()
    items = [
        AuditEventOut(
            id=e.id,
            created_at=e.created_at,
            actor_name=name,
            action=e.action,
            target_type=e.target_type,
            target_id=e.target_id,
            target_label=e.target_label,
            details=e.details,
        )
        for e, name in rows[:limit]
    ]
    more = len(rows) > limit
    return AuditPage(
        items=items,
        next_cursor=encode_cursor(items[-1].created_at, items[-1].id) if more else None,
    )
