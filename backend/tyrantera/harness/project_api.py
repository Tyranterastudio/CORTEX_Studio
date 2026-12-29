"""Projects, who is in them, and which harnesses."""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, StringConstraints

from tyrantera.core.db import SessionDep
from tyrantera.harness import projects
from tyrantera.identity.access import ROLE_PERMISSIONS, Access, Permission, require
from tyrantera.identity.models import Project, Role

router = APIRouter(prefix="/v1/workspaces/{workspace_id}", tags=["projects"])

CanRead = Annotated[Access, Depends(require(Permission.harness_read))]
CanManage = Annotated[Access, Depends(require(Permission.projects_manage))]

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
ProjectRole = Literal[Role.developer, Role.evaluator, Role.operator, Role.viewer]


class ProjectIn(BaseModel):
    name: Name
    description: Description = ""
    private: bool = Field(
        default=False,
        description="Hides it and its harnesses from everyone but its members, and owners and "
        "admins of the workspace.",
    )


class ProjectPatch(BaseModel):
    name: Name | None = None
    description: Description | None = None
    private: bool | None = None


class ProjectOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    private: bool
    created_at: datetime

    @classmethod
    def build(cls, project: Project) -> "ProjectOut":
        return cls.model_validate(project, from_attributes=True)


class ProjectSummary(ProjectOut):
    role: Role = Field(description="The one that counts for you there.")
    permissions: list[Permission] = Field(description="What you may do with its harnesses.")
    harness_count: int = Field(description="Without archived ones.")


class ProjectMemberIn(BaseModel):
    role: ProjectRole


class ProjectMemberOut(BaseModel):
    user_id: uuid.UUID
    name: str
    email: str
    role: Role = Field(description="Counts here instead of the one in the workspace.")
    workspace_role: Role = Field(
        description="An owner or admin can do everything here, whatever their role in the project."
    )


class HarnessPlace(BaseModel):
    project_id: uuid.UUID | None = Field(description="Null takes it out of its project.")


@router.get("/projects")
async def list_projects(access: CanRead, session: SessionDep) -> list[ProjectSummary]:
    """The projects you may see, by name."""
    return [
        ProjectSummary(
            **ProjectOut.build(project).model_dump(),
            role=role,
            permissions=sorted(ROLE_PERMISSIONS[role]),
            harness_count=count,
        )
        for project, role, count in await projects.visible(session, access)
    ]


@router.post("/projects", status_code=201)
async def create_project(body: ProjectIn, access: CanManage, session: SessionDep) -> ProjectOut:
    project = await projects.create(session, access, **body.model_dump())
    await session.commit()
    return ProjectOut.build(project)


@router.patch("/projects/{project_id}")
async def change_project(
    project_id: uuid.UUID, body: ProjectPatch, access: CanManage, session: SessionDep
) -> ProjectOut:
    project = await projects.change(session, access, project_id, body.model_dump())
    await session.commit()
    return ProjectOut.build(project)


@router.delete("/projects/{project_id}", status_code=204)
async def delete_project(project_id: uuid.UUID, access: CanManage, session: SessionDep) -> None:
    """Only one without harnesses, since those of a private one would become visible to all."""
    await projects.delete(session, access, project_id)
    await session.commit()


@router.get("/projects/{project_id}/members")
async def list_project_members(
    project_id: uuid.UUID, access: CanRead, session: SessionDep
) -> list[ProjectMemberOut]:
    """Who has a role of their own in it. In an open one the others keep their workspace role."""
    project, _ = await projects.find(session, access, project_id)
    return [
        ProjectMemberOut(
            user_id=user.id,
            name=user.name,
            email=user.email,
            role=Role(member.role),
            workspace_role=workspace_role,
        )
        for user, member, workspace_role in await projects.members(session, project)
    ]


@router.put("/projects/{project_id}/members/{user_id}", status_code=204)
async def set_project_member(
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    body: ProjectMemberIn,
    access: CanManage,
    session: SessionDep,
) -> None:
    """Give someone in the workspace a role in this project, or another one."""
    await projects.set_member(session, access, project_id, user_id, body.role)
    await session.commit()


@router.delete("/projects/{project_id}/members/{user_id}", status_code=204)
async def remove_project_member(
    project_id: uuid.UUID, user_id: uuid.UUID, access: CanManage, session: SessionDep
) -> None:
    """Take their role in the project away. In an open project their workspace role counts again."""
    await projects.remove_member(session, access, project_id, user_id)
    await session.commit()


@router.put("/harnesses/{harness_id}/project", status_code=204)
async def move_harness(
    harness_id: uuid.UUID, body: HarnessPlace, access: CanManage, session: SessionDep
) -> None:
    """Changes who can see the harness and what they may do with it."""
    await projects.move(session, access, harness_id, body.project_id)
    await session.commit()
