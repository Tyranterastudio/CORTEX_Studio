import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select

from tyrantera.core.db import SessionDep
from tyrantera.core.errors import NotFound
from tyrantera.harness import service
from tyrantera.harness.access_keys import digest, new_secret
from tyrantera.harness.models import AccessKey
from tyrantera.harness.releases import ReleaseStage, require_stage
from tyrantera.identity.access import Access, Permission, require
from tyrantera.identity.models import User

router = APIRouter(
    prefix="/v1/workspaces/{workspace_id}/harnesses/{harness_id}/access-keys", tags=["access keys"]
)

CanRead = Annotated[Access, Depends(require(Permission.harness_read))]
CanStage = Annotated[Access, Depends(require(Permission.release_staging))]


class AccessKeyIn(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    stage: ReleaseStage
    expires_in_days: Annotated[int, Field(ge=1, le=3650)] | None = Field(
        description="Null for a key that does not expire."
    )
    runs_per_minute: Annotated[int, Field(ge=1, le=6_000)] = 60


class AccessKeyOut(BaseModel):
    id: uuid.UUID
    name: str
    stage: ReleaseStage
    ending: str = Field(description="The last characters of the key.")
    runs_per_minute: int
    created_by: str
    created_at: datetime
    expires_at: datetime | None
    last_used_at: datetime | None = Field(description="To within a minute.")
    revoked_at: datetime | None


class NewAccessKey(BaseModel):
    key: AccessKeyOut
    secret: str = Field(description="The key itself. This is the only time it is returned.")


def _out(key: AccessKey, created_by: str) -> AccessKeyOut:
    fields = {n: getattr(key, n) for n in AccessKeyOut.model_fields if n != "created_by"}
    return AccessKeyOut.model_validate({**fields, "created_by": created_by})


@router.get("")
async def list_access_keys(
    harness_id: uuid.UUID, access: CanRead, session: SessionDep
) -> list[AccessKeyOut]:
    """Newest first, with those that were revoked. The keys themselves are never returned."""
    harness = await service.get(session, access, harness_id)
    rows = await session.execute(
        select(AccessKey, User.name)
        .join(User, User.id == AccessKey.created_by)
        .where(AccessKey.harness_id == harness.id)
        .order_by(AccessKey.created_at.desc(), AccessKey.id)
    )
    return [_out(key, name) for key, name in rows]


@router.post("", status_code=201)
async def create_access_key(
    harness_id: uuid.UUID,
    body: AccessKeyIn,
    access: CanStage,
    session: SessionDep,
    response: Response,
) -> NewAccessKey:
    """Make a key for one stage. It takes the same role as releasing to that stage."""
    require_stage(access, body.stage)
    harness = await service.get_for_update(session, access, harness_id)
    secret, now = new_secret(), datetime.now(UTC)
    days = body.expires_in_days
    key = AccessKey(
        id=uuid.uuid4(),
        workspace_id=harness.workspace_id,
        harness_id=harness.id,
        stage=body.stage,
        name=body.name,
        key_hash=digest(secret),
        ending=secret[-4:],
        runs_per_minute=body.runs_per_minute,
        created_by=access.user.id,
        created_at=now,
        expires_at=now + timedelta(days=days) if days else None,
    )
    session.add(key)
    service.record(
        session, access, harness, "access_key.created", key=key.name, stage=body.stage.value
    )
    await session.commit()
    response.headers["Cache-Control"] = "no-store"
    return NewAccessKey(key=_out(key, access.user.name), secret=secret)


@router.delete("/{key_id}", status_code=204)
async def revoke_access_key(
    harness_id: uuid.UUID, key_id: uuid.UUID, access: CanStage, session: SessionDep
) -> None:
    """Refuse the key from now on. Runs that already started go on, and background runs that
    still wait end as cancelled. It cannot be undone."""
    # Not `get_for_update`: a key of an archived harness must still be revocable.
    harness = await service.get(session, access, harness_id)
    key = await session.scalar(
        select(AccessKey)
        .where(AccessKey.id == key_id, AccessKey.harness_id == harness.id)
        .with_for_update()
    )
    if key is None:
        raise NotFound("There is no such access key.")
    require_stage(access, ReleaseStage(key.stage))
    if key.revoked_at is None:
        key.revoked_at = datetime.now(UTC)
        service.record(
            session, access, harness, "access_key.revoked", key=key.name, stage=key.stage
        )
    await session.commit()
