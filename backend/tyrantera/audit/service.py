import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from tyrantera.audit.models import AuditEvent


def record(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    actor_id: uuid.UUID,
    action: str,
    target_type: str,
    target_id: uuid.UUID,
    target_label: str,
    **details: Any,
) -> None:
    """Add an audit event to the caller's transaction, so it commits with the change it records.

    Details hold identifiers and summaries. Never pass configuration content or credentials.
    """
    session.add(
        AuditEvent(
            workspace_id=workspace_id,
            actor_id=actor_id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            target_label=target_label,
            details=details,
        )
    )
