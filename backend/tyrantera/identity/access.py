"""Who is calling, which workspace they are in, and what their role allows.

Every workspace route depends on `require(<permission>)`. A caller who is not a member gets the
same 404 as for a workspace that does not exist, so ids cannot be probed.

For a harness in a project, `harness_roles` decides what the role is. Why it works
this way is in docs/adr/0009-projects.md.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Annotated

from fastapi import Cookie, Depends, Request
from sqlalchemy import Select, Uuid, case, column, null, select, table
from sqlalchemy.ext.asyncio import AsyncSession

from tyrantera.core.db import SessionDep
from tyrantera.core.errors import Forbidden, NotFound, Unauthenticated
from tyrantera.identity import sessions
from tyrantera.identity.models import Membership, Project, ProjectMember, Role, User, Workspace


class Permission(StrEnum):
    harness_read = "harness:read"
    harness_write = "harness:write"
    harness_run = "harness:run"
    run_review = "run:review"
    evaluation_write = "evaluation:write"
    release_staging = "release:staging"
    release_production = "release:production"
    harness_archive = "harness:archive"
    credentials_manage = "credentials:manage"
    workspace_manage = "workspace:manage"
    members_manage = "members:manage"
    projects_manage = "projects:manage"
    audit_read = "audit:read"


_ALL = frozenset(Permission)
_READ = frozenset({Permission.harness_read})
_RUN = _READ | {Permission.harness_run}

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.owner: _ALL,
    Role.admin: _ALL,
    Role.developer: _RUN
    | {Permission.harness_write, Permission.evaluation_write, Permission.release_staging},
    Role.evaluator: _RUN | {Permission.evaluation_write},
    Role.operator: _RUN
    | {Permission.run_review, Permission.release_staging, Permission.release_production},
    Role.viewer: _READ,
}


def may(role: Role, permission: Permission) -> bool:
    return permission in ROLE_PERMISSIONS[role]


async def current_user(
    session: SessionDep, tyr_session: Annotated[str | None, Cookie()] = None
) -> User:
    user = await sessions.resolve(session, tyr_session) if tyr_session else None
    if user is None:
        raise Unauthenticated("Sign in to continue.")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


@dataclass(frozen=True)
class Access:
    user: User
    workspace: Workspace
    role: Role

    def can(self, permission: Permission) -> bool:
        return may(self.role, permission)


# Only what access needs. The harness module depends on this one, so not the other way round.
_harnesses = table(
    "harnesses", column("id", Uuid), column("workspace_id", Uuid), column("project_id", Uuid)
)
_OVER_ALL = (Role.owner, Role.admin)

_role_in_project = case(
    (Membership.role.in_(_OVER_ALL), Membership.role),
    (ProjectMember.role.is_not(None), ProjectMember.role),
    (Project.private.is_(True), null()),
    else_=Membership.role,
)


def harness_roles() -> Select[uuid.UUID, uuid.UUID, str]:
    """The `user_id`, `harness_id` and `role` of everyone who may see a harness."""
    return (
        select(
            Membership.user_id,
            _harnesses.c.id.label("harness_id"),
            _role_in_project.label("role"),
        )
        .join(_harnesses, _harnesses.c.workspace_id == Membership.workspace_id)
        .outerjoin(Project, Project.id == _harnesses.c.project_id)
        .outerjoin(
            ProjectMember,
            (ProjectMember.project_id == Project.id)
            & (ProjectMember.user_id == Membership.user_id),
        )
        .where(_role_in_project.is_not(None))
    )


def visible_harnesses(access: Access) -> Select[uuid.UUID]:
    """The ids of the harnesses this person may see, for use inside another query."""
    return (
        harness_roles()
        .where(Membership.workspace_id == access.workspace.id, Membership.user_id == access.user.id)
        .with_only_columns(_harnesses.c.id)
    )


def project_roles(access: Access) -> Select[Project, str]:
    """The projects this person may see, with their role in each."""
    return (
        select(Project, _role_in_project.label("role"))
        .join(Membership, Membership.workspace_id == Project.workspace_id)
        .outerjoin(
            ProjectMember,
            (ProjectMember.project_id == Project.id)
            & (ProjectMember.user_id == Membership.user_id),
        )
        .where(
            Project.workspace_id == access.workspace.id,
            Membership.user_id == access.user.id,
            _role_in_project.is_not(None),
        )
    )


async def roles_in(session: AsyncSession, access: Access) -> dict[uuid.UUID, Role]:
    """This person's role for each harness of the workspace that they may see."""
    rows = await session.execute(
        harness_roles().where(
            Membership.workspace_id == access.workspace.id, Membership.user_id == access.user.id
        )
    )
    return {harness_id: Role(role) for _, harness_id, role in rows}


def ensure(role: Role, permission: Permission) -> None:
    if not may(role, permission):
        raise Forbidden(
            f"The {role} role cannot do this.",
            details={"required_permission": permission, "role": role},
        )


async def _member(session: AsyncSession, workspace_id: uuid.UUID, user: User) -> Access:
    row = (
        await session.execute(
            select(Workspace, Membership.role)
            .join(Membership, Membership.workspace_id == Workspace.id)
            .where(Workspace.id == workspace_id, Membership.user_id == user.id)
        )
    ).one_or_none()
    if row is None:
        raise NotFound("Workspace not found.")
    workspace, role = row
    return Access(user=user, workspace=workspace, role=Role(role))


def require(permission: Permission) -> Callable[..., Awaitable[Access]]:
    """With a harness in the address, the role is the one for that harness."""

    async def dependency(
        workspace_id: uuid.UUID, user: CurrentUser, session: SessionDep, request: Request
    ) -> Access:
        access = await _member(session, workspace_id, user)
        if "harness_id" in request.path_params:
            access = await _for_harness(session, access, request.path_params["harness_id"])
        ensure(access.role, permission)
        return access

    return dependency


async def _for_harness(session: AsyncSession, access: Access, given: str) -> Access:
    try:
        harness_id = uuid.UUID(given)
    except ValueError:
        # The route refuses it, and says what is wrong with it.
        return access
    role = await session.scalar(
        harness_roles()
        .where(
            Membership.workspace_id == access.workspace.id,
            Membership.user_id == access.user.id,
            _harnesses.c.id == harness_id,
        )
        .with_only_columns(_role_in_project)
    )
    if role is None:
        # The same for one that is hidden and one that does not exist.
        raise NotFound("Harness not found.")
    return replace(access, role=Role(role))


def require_somewhere(permission: Permission) -> Callable[..., Awaitable[Access]]:
    """For routes that find out later which harness it is about, and check the role for it then.

    Refuses who may not do this in the workspace, nor in any of its projects.
    """

    async def dependency(workspace_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> Access:
        access = await _member(session, workspace_id, user)
        if not access.can(permission):
            roles = [Role(role) for _, role in await session.execute(project_roles(access))]
            if not any(may(role, permission) for role in roles):
                ensure(access.role, permission)
        return access

    return dependency
