import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select

from tyrantera.core.config import SettingsDep
from tyrantera.core.db import SessionDep
from tyrantera.core.errors import Forbidden
from tyrantera.harness import releases, service
from tyrantera.harness.models import Release
from tyrantera.harness.releases import Evidence, Readiness, ReleaseKind, ReleaseStage
from tyrantera.identity.access import Access, Permission, require
from tyrantera.identity.models import User

router = APIRouter(prefix="/v1/workspaces/{workspace_id}/harnesses/{harness_id}", tags=["releases"])

CanRead = Annotated[Access, Depends(require(Permission.harness_read))]
CanStage = Annotated[Access, Depends(require(Permission.release_staging))]
CanRelease = Annotated[Access, Depends(require(Permission.release_production))]
Number = Annotated[int, Field(ge=1, le=2_147_483_647)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class StageChange(BaseModel):
    replaces: Number | None = Field(
        description="The revision you saw in the stage, or null for none. Refused if it changed."
    )
    note: Note = ""


class PromoteIn(StageChange):
    stage: ReleaseStage
    revision: Number


class RollbackIn(StageChange):
    revision: Number


class WithdrawIn(StageChange):
    stage: ReleaseStage


class ReleaseOut(BaseModel):
    number: int
    stage: ReleaseStage
    kind: ReleaseKind
    revision: int | None = Field(description="Null when the stage was emptied.")
    replaced: int | None
    note: str
    evidence: list[Evidence] = Field(description="What its evaluations showed at the time.")
    user_name: str
    created_at: datetime


class ReleasesOut(BaseModel):
    staging: int | None = Field(description="The revision in the stage. Null when it is empty.")
    production: int | None
    history: list[ReleaseOut] = Field(description="Newest first.")
    earlier: list[int] = Field(
        description="Revisions that production has run before and can go back to, latest first."
    )


@router.get("/releases")
async def list_releases(
    harness_id: uuid.UUID,
    access: CanRead,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ReleasesOut:
    harness = await service.get(session, access, harness_id)
    rows = await session.execute(
        select(Release, User.name)
        .join(User, User.id == Release.user_id)
        .where(Release.harness_id == harness.id)
        .order_by(Release.number.desc())
        .limit(limit)
    )
    ran = await session.scalars(
        select(Release.revision)
        .where(
            Release.harness_id == harness.id,
            Release.stage == ReleaseStage.production,
            Release.revision.is_not(None),
        )
        .order_by(Release.number.desc())
    )
    production = await releases.serving(session, harness, ReleaseStage.production)
    return ReleasesOut(
        staging=await releases.serving(session, harness, ReleaseStage.staging),
        production=production,
        history=[_out(release, name) for release, name in rows],
        earlier=[r for r in dict.fromkeys(ran) if r is not None and r != production],
    )


def _out(release: Release, user_name: str) -> ReleaseOut:
    return ReleaseOut.model_validate(
        {
            name: user_name if name == "user_name" else getattr(release, name)
            for name in ReleaseOut.model_fields
        }
    )


@router.get("/releases/readiness")
async def check_readiness(
    harness_id: uuid.UUID,
    stage: ReleaseStage,
    revision: Annotated[int, Query(ge=1, le=2_147_483_647)],
    access: CanRead,
    session: SessionDep,
    settings: SettingsDep,
) -> Readiness:
    """What promoting would check, without doing it."""
    harness = await service.get(session, access, harness_id)
    return await releases.readiness(session, harness, stage, revision, settings)


@router.post("/releases", status_code=201)
async def promote(
    harness_id: uuid.UUID,
    body: PromoteIn,
    access: CanStage,
    session: SessionDep,
    settings: SettingsDep,
) -> ReleaseOut:
    """Let a revision serve a stage.

    Production takes only the revision in staging, and only when its latest evaluation on every
    test set it was evaluated on clears its release bars.
    """
    _allow(access, body.stage)
    release = await releases.promote(
        session,
        access,
        harness_id,
        body.stage,
        body.revision,
        replaces=body.replaces,
        note=body.note,
        settings=settings,
    )
    await session.commit()
    return _out(release, access.user.name)


@router.post("/releases/rollback", status_code=201)
async def roll_back(
    harness_id: uuid.UUID,
    body: RollbackIn,
    access: CanRelease,
    session: SessionDep,
    settings: SettingsDep,
) -> ReleaseOut:
    """Put a revision back into production that has been there before, without evaluating again."""
    release = await releases.roll_back(
        session,
        access,
        harness_id,
        body.revision,
        replaces=body.replaces,
        note=body.note,
        settings=settings,
    )
    await session.commit()
    return _out(release, access.user.name)


@router.post("/releases/withdraw", status_code=201)
async def withdraw(
    harness_id: uuid.UUID, body: WithdrawIn, access: CanStage, session: SessionDep
) -> ReleaseOut:
    """Empty a stage. Requests to run it are refused from then on."""
    _allow(access, body.stage)
    release = await releases.withdraw(
        session, access, harness_id, body.stage, replaces=body.replaces, note=body.note
    )
    await session.commit()
    return _out(release, access.user.name)


def _allow(access: Access, stage: ReleaseStage) -> None:
    if stage == ReleaseStage.production and not access.can(Permission.release_production):
        raise Forbidden(
            f"The {access.role} role cannot change production.",
            details={"required_permission": Permission.release_production, "role": access.role},
        )
