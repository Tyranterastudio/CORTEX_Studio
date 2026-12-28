"""Who is calling, which workspace they are in, and what their role allows.

Every workspace route depends on `require(<permission>)`. A caller who is not a member gets the
same 404 as for a workspace that does not exist, so ids cannot be probed.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated

from fastapi import Cookie, Depends
from sqlalchemy import select

from tyrantera.core.db import SessionDep
from tyrantera.core.errors import Forbidden, NotFound, Unauthenticated
from tyrantera.identity import sessions
from tyrantera.identity.models import Membership, Role, User, Workspace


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
        return permission in ROLE_PERMISSIONS[self.role]


def require(permission: Permission) -> Callable[..., Awaitable[Access]]:
    async def dependency(workspace_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> Access:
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
        access = Access(user=user, workspace=workspace, role=Role(role))
        if not access.can(permission):
            raise Forbidden(
                f"The {access.role} role cannot do this.",
                details={"required_permission": permission, "role": access.role},
            )
        return access

    return dependency
