import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, StringConstraints

from tyrantera.core.db import SessionDep
from tyrantera.core.errors import NotFound
from tyrantera.harness import fragments
from tyrantera.harness.domain.config import Slug
from tyrantera.harness.domain.template import placeholders
from tyrantera.identity.access import Access, Permission, require

router = APIRouter(prefix="/v1/workspaces/{workspace_id}/fragments", tags=["fragments"])

CanRead = Annotated[Access, Depends(require(Permission.harness_read))]
CanWrite = Annotated[Access, Depends(require(Permission.harness_write))]

Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
Number = Annotated[int, Field(ge=1, le=2_147_483_647)]
# Not stripped: spaces and line breaks around it are part of what the author wrote.
NewText = Annotated[str, StringConstraints(max_length=20_000, pattern=r"\S")]


class FragmentIn(BaseModel):
    name: Slug = Field(description="How prompts refer to it. It cannot be changed later.")
    description: Description = ""
    text: NewText


class FragmentPatch(BaseModel):
    description: Description | None = None
    archived: bool | None = None


class FragmentRevisionIn(BaseModel):
    base_revision: Number
    text: NewText
    message: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ""


class FragmentUser(BaseModel):
    harness_id: uuid.UUID
    harness_name: str
    revision: int = Field(description="The revision of the fragment that this harness has.")


class FragmentOut(BaseModel):
    name: str
    description: str
    revision: int = Field(description="The latest one, which `text` is from.")
    text: str
    variables: list[str] = Field(description="Variables the text uses. Harnesses declare them.")
    author_name: str
    updated_at: datetime
    archived_at: datetime | None
    used_by: list[FragmentUser] = Field(description="Harnesses whose latest revision has it.")


class FragmentRevisionOut(BaseModel):
    number: int
    text: str
    message: str
    author_name: str
    created_at: datetime


class FragmentRevisionPage(BaseModel):
    items: list[FragmentRevisionOut]
    next_before: int | None


async def _out(session: SessionDep, access: Access, name: str | None = None) -> list[FragmentOut]:
    users = await fragments.users(session, access)
    return [
        FragmentOut(
            name=row.name,
            description=row.description,
            revision=revision.number,
            text=revision.text,
            variables=sorted(placeholders(revision.text)[0]),
            author_name=author,
            updated_at=revision.created_at,
            archived_at=row.archived_at,
            used_by=[
                FragmentUser(harness_id=id_, harness_name=harness, revision=number)
                for id_, harness, number in users.get(row.name, [])
            ],
        )
        for row, revision, author in await fragments.latest(session, access, name)
    ]


async def _one(session: SessionDep, access: Access, name: str) -> FragmentOut:
    found = await _out(session, access, name)
    if not found:
        raise NotFound("There is no such fragment.")
    return found[0]


@router.get("")
async def list_fragments(access: CanRead, session: SessionDep) -> list[FragmentOut]:
    """Every fragment of the workspace at its latest revision, with archived ones, by name."""
    return await _out(session, access)


@router.post("", status_code=201)
async def create_fragment(body: FragmentIn, access: CanWrite, session: SessionDep) -> FragmentOut:
    await fragments.create(
        session, access, name=body.name, description=body.description, text=body.text
    )
    await session.commit()
    return await _one(session, access, body.name)


@router.patch("/{name}")
async def update_fragment(
    name: Slug, body: FragmentPatch, access: CanWrite, session: SessionDep
) -> FragmentOut:
    """Describe, archive or restore it. Harnesses that have an archived one keep working."""
    await fragments.update(
        session, access, name, description=body.description, archived=body.archived
    )
    await session.commit()
    return await _one(session, access, name)


@router.post("/{name}/revisions")
async def save_fragment(
    name: Slug, body: FragmentRevisionIn, access: CanWrite, session: SessionDep
) -> FragmentOut:
    """Save the text as a new revision. No harness changes until someone updates it there."""
    await fragments.save(
        session,
        access,
        name,
        text=body.text,
        message=body.message,
        base_revision=body.base_revision,
    )
    await session.commit()
    return await _one(session, access, name)


@router.get("/{name}/revisions")
async def list_fragment_revisions(
    name: Slug,
    access: CanRead,
    session: SessionDep,
    before: Annotated[int | None, Query(ge=1, le=2_147_483_647)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> FragmentRevisionPage:
    row = await fragments.get(session, access, name)
    found = await fragments.revisions(session, row, before=before, limit=limit + 1)
    items = [
        FragmentRevisionOut(
            number=revision.number,
            text=revision.text,
            message=revision.message,
            author_name=author,
            created_at=revision.created_at,
        )
        for revision, author in found[:limit]
    ]
    return FragmentRevisionPage(
        items=items, next_before=items[-1].number if len(found) > limit else None
    )
