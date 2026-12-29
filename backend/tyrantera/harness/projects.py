"""Projects: some of a workspace's harnesses, with access of their own.

Who may see and do what is decided in identity/access.py. Why is in docs/adr/0009-projects.md.
"""

import uuid
from dataclasses import replace
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from tyrantera.audit import service as audit
from tyrantera.core.errors import Conflict, Invalid, NotFound
from tyrantera.harness import service
from tyrantera.harness.models import Harness
from tyrantera.identity.access import Access, project_roles
from tyrantera.identity.models import Membership, Project, ProjectMember, Role, User


def _record(
    session: AsyncSession, access: Access, project: Project, action: str, **details: Any
) -> None:
    audit.record(
        session,
        workspace_id=access.workspace.id,
        actor_id=access.user.id,
        action=action,
        target_type="project",
        target_id=project.id,
        target_label=project.name,
        **details,
    )


async def find(
    session: AsyncSession, access: Access, project_id: uuid.UUID, *, lock: bool = False
) -> tuple[Project, Role]:
    query = project_roles(access).where(Project.id == project_id)
    if lock:
        query = query.with_for_update(of=Project)
    row = (await session.execute(query)).one_or_none()
    if row is None:
        raise NotFound("Project not found.")
    project, role = row
    return project, Role(role)


async def in_project(session: AsyncSession, access: Access, project_id: uuid.UUID | None) -> Access:
    """With the role that counts there."""
    if project_id is None:
        return access
    _, role = await find(session, access, project_id)
    return replace(access, role=role)


async def visible(session: AsyncSession, access: Access) -> list[tuple[Project, Role, int]]:
    """The projects this person may see, with their role and how many harnesses are in use."""
    count = (
        select(func.count())
        .where(Harness.project_id == Project.id, Harness.archived_at.is_(None))
        .scalar_subquery()
    )
    rows = await session.execute(
        project_roles(access).add_columns(count).order_by(func.lower(Project.name), Project.id)
    )
    return [(project, Role(role), harnesses) for project, role, harnesses in rows]


async def members(
    session: AsyncSession, project: Project
) -> list[tuple[User, ProjectMember, Role]]:
    """Who has a role of their own in it, and their role in the workspace."""
    rows = await session.execute(
        select(User, ProjectMember, Membership.role)
        .join(ProjectMember, ProjectMember.user_id == User.id)
        .join(
            Membership,
            (Membership.user_id == User.id) & (Membership.workspace_id == project.workspace_id),
        )
        .where(ProjectMember.project_id == project.id)
        .order_by(func.lower(User.name), User.id)
    )
    return [(user, member, Role(role)) for user, member, role in rows]


async def _store(session: AsyncSession) -> None:
    try:
        await session.flush()
    except IntegrityError as error:
        raise Conflict("This workspace has a project with that name.", code="name_taken") from error


async def create(
    session: AsyncSession, access: Access, *, name: str, description: str, private: bool
) -> Project:
    project = Project(
        workspace_id=access.workspace.id, name=name, description=description, private=private
    )
    session.add(project)
    await _store(session)
    _record(session, access, project, "project.created", private=private)
    return project


async def change(
    session: AsyncSession, access: Access, project_id: uuid.UUID, given: dict[str, Any]
) -> Project:
    project, _ = await find(session, access, project_id, lock=True)
    changed = {k: v for k, v in given.items() if v is not None and v != getattr(project, k)}
    if changed:
        for field, value in changed.items():
            setattr(project, field, value)
        await _store(session)
        visible_to = {"private": changed["private"]} if "private" in changed else {}
        _record(session, access, project, "project.updated", fields=sorted(changed), **visible_to)
    return project


async def delete(session: AsyncSession, access: Access, project_id: uuid.UUID) -> None:
    project, _ = await find(session, access, project_id, lock=True)
    # Holding the lock, nobody can put one in meanwhile, because that refers to this row.
    left = await session.scalar(select(func.count()).where(Harness.project_id == project.id))
    if left:
        raise Conflict(
            f"This project still has {left} harness{'es' if left > 1 else ''}, counting archived "
            "ones. Move them first.",
            code="project_not_empty",
        )
    _record(session, access, project, "project.deleted")
    await session.delete(project)


async def set_member(
    session: AsyncSession,
    access: Access,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    role: Role,
) -> None:
    project, _ = await find(session, access, project_id, lock=True)
    row = (
        await session.execute(
            select(User, Membership)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.workspace_id == access.workspace.id, User.id == user_id)
            .with_for_update(of=Membership)
        )
    ).one_or_none()
    if row is None:
        raise NotFound("This person is not in the workspace. Add them there first.")
    user, membership = row
    if membership.role in (Role.owner, Role.admin):
        raise Invalid(
            f"{user.name} is {membership.role} of the workspace and can do everything already.",
            code="over_all_projects",
        )
    member = await session.get(ProjectMember, (project.id, user_id))
    previous = member and member.role
    if previous == role:
        return
    if member is None:
        session.add(
            ProjectMember(
                project_id=project.id, user_id=user_id, workspace_id=access.workspace.id, role=role
            )
        )
    else:
        member.role = role
    _record(
        session, access, project, "project.member_set", person=user.email, role=role,
        **({"previous": previous} if previous else {}),
    )  # fmt: skip


async def remove_member(
    session: AsyncSession, access: Access, project_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    project, _ = await find(session, access, project_id, lock=True)
    member = await session.get(ProjectMember, (project.id, user_id))
    if member is None:
        raise NotFound("This person has no role of their own in this project.")
    user = await session.get_one(User, user_id)
    await session.delete(member)
    _record(session, access, project, "project.member_removed", person=user.email, role=member.role)


async def move(
    session: AsyncSession, access: Access, harness_id: uuid.UUID, project_id: uuid.UUID | None
) -> Harness:
    """Put a harness in a project, or in none. Archived ones too, so a project can be emptied."""
    harness = await service.get(session, access, harness_id, lock=True)
    if harness.project_id == project_id:
        return harness
    names: dict[uuid.UUID | None, str | None] = {None: None}
    for id_ in {harness.project_id, project_id} - {None}:
        assert id_ is not None  # noqa: S101
        project, _ = await find(session, access, id_)
        names[id_] = project.name
    details = {"from_project": names[harness.project_id], "to_project": names[project_id]}
    harness.project_id = project_id
    try:
        await session.flush()
    except IntegrityError as error:
        raise NotFound("Project not found.") from error
    service.record(session, access, harness, "harness.moved", **details)
    return harness
