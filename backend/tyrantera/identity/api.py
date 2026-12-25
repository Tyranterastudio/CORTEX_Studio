import uuid
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Response
from pydantic import BaseModel, EmailStr, Field, StringConstraints

from tyrantera.core.config import Settings, get_settings
from tyrantera.core.db import SessionDep
from tyrantera.identity import service, sessions
from tyrantera.identity.access import (
    ROLE_PERMISSIONS,
    Access,
    CurrentUser,
    Permission,
    require,
)
from tyrantera.identity.models import Membership, Role, User, Workspace

router = APIRouter(prefix="/v1")
SettingsDep = Annotated[Settings, Depends(get_settings)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class RegisterIn(BaseModel):
    email: EmailStr
    name: Name
    password: Annotated[str, Field(min_length=10, max_length=200)]


class LoginIn(BaseModel):
    email: EmailStr
    password: Annotated[str, Field(max_length=200)]


class WorkspaceIn(BaseModel):
    name: Name


class WorkspaceOut(BaseModel):
    id: uuid.UUID
    name: str
    role: Role
    permissions: list[Permission]

    @classmethod
    def build(cls, workspace: Workspace, role: Role) -> "WorkspaceOut":
        return cls(
            id=workspace.id,
            name=workspace.name,
            role=role,
            permissions=sorted(ROLE_PERMISSIONS[role]),
        )


class MeOut(BaseModel):
    id: uuid.UUID
    email: str
    name: str
    workspaces: list[WorkspaceOut]


class MemberIn(BaseModel):
    email: EmailStr
    role: Role


class RoleIn(BaseModel):
    role: Role


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    name: str
    role: Role
    joined_at: datetime

    @classmethod
    def build(cls, user: User, membership: Membership) -> "MemberOut":
        return cls(
            user_id=user.id,
            email=user.email,
            name=user.name,
            role=Role(membership.role),
            joined_at=membership.created_at,
        )


async def _me(session: SessionDep, user: User) -> MeOut:
    workspaces = await service.list_workspaces(session, user)
    return MeOut(
        id=user.id,
        email=user.email,
        name=user.name,
        workspaces=[WorkspaceOut.build(w, r) for w, r in workspaces],
    )


async def _sign_in(
    session: SessionDep, settings: Settings, user: User, response: Response
) -> MeOut:
    ttl = timedelta(hours=settings.session_ttl_hours)
    token = await sessions.issue(session, user, ttl)
    await session.commit()
    response.set_cookie(
        "tyr_session",
        token,
        max_age=int(ttl.total_seconds()),
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    return await _me(session, user)


@router.post("/auth/register", status_code=201, tags=["auth"])
async def register(
    body: RegisterIn, session: SessionDep, settings: SettingsDep, response: Response
) -> MeOut:
    user = await service.register(
        session, settings, email=body.email, name=body.name, password=body.password
    )
    return await _sign_in(session, settings, user, response)


@router.post("/auth/login", tags=["auth"])
async def login(
    body: LoginIn, session: SessionDep, settings: SettingsDep, response: Response
) -> MeOut:
    user = await service.authenticate(session, settings, email=body.email, password=body.password)
    return await _sign_in(session, settings, user, response)


@router.post("/auth/logout", status_code=204, tags=["auth"])
async def logout(
    session: SessionDep, response: Response, tyr_session: Annotated[str | None, Cookie()] = None
) -> None:
    if tyr_session:
        await sessions.revoke(session, tyr_session)
        await session.commit()
    response.delete_cookie("tyr_session", path="/")


@router.get("/me", tags=["auth"])
async def me(user: CurrentUser, session: SessionDep) -> MeOut:
    return await _me(session, user)


@router.post("/workspaces", status_code=201, tags=["workspaces"])
async def create_workspace(
    body: WorkspaceIn, user: CurrentUser, session: SessionDep
) -> WorkspaceOut:
    workspace = await service.create_workspace(session, user, body.name)
    await session.commit()
    return WorkspaceOut.build(workspace, Role.owner)


CanManageWorkspace = Annotated[Access, Depends(require(Permission.workspace_manage))]
CanManageMembers = Annotated[Access, Depends(require(Permission.members_manage))]
CanRead = Annotated[Access, Depends(require(Permission.harness_read))]


@router.patch("/workspaces/{workspace_id}", tags=["workspaces"])
async def rename_workspace(
    body: WorkspaceIn, access: CanManageWorkspace, session: SessionDep
) -> WorkspaceOut:
    workspace = await service.rename_workspace(session, access, body.name)
    await session.commit()
    return WorkspaceOut.build(workspace, access.role)


@router.get("/workspaces/{workspace_id}/members", tags=["workspaces"])
async def list_members(access: CanRead, session: SessionDep) -> list[MemberOut]:
    return [
        MemberOut.build(u, m) for u, m in await service.list_members(session, access.workspace.id)
    ]


@router.post("/workspaces/{workspace_id}/members", status_code=201, tags=["workspaces"])
async def add_member(body: MemberIn, access: CanManageMembers, session: SessionDep) -> MemberOut:
    user, membership = await service.add_member(session, access, email=body.email, role=body.role)
    await session.commit()
    return MemberOut.build(user, membership)


@router.patch("/workspaces/{workspace_id}/members/{user_id}", tags=["workspaces"])
async def change_role(
    user_id: uuid.UUID, body: RoleIn, access: CanManageMembers, session: SessionDep
) -> MemberOut:
    user, membership = await service.change_role(session, access, user_id, body.role)
    await session.commit()
    return MemberOut.build(user, membership)


@router.delete("/workspaces/{workspace_id}/members/{user_id}", status_code=204, tags=["workspaces"])
async def remove_member(user_id: uuid.UUID, access: CanManageMembers, session: SessionDep) -> None:
    await service.remove_member(session, access, user_id)
    await session.commit()
