"""Prompt text that a workspace's harnesses share.

A harness holds a copy of the revision it uses, so that a revision of a harness stays complete and
never changes. Saving checks each copy against the original, so its name and number can be trusted.
"""

import uuid
from typing import Any

from sqlalchemy import func, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from tyrantera.audit import service as audit
from tyrantera.core.errors import Conflict, Invalid, NotFound
from tyrantera.harness.domain.config import HarnessConfig
from tyrantera.harness.domain.template import fragment_uses, placeholders
from tyrantera.harness.models import (
    Harness,
    HarnessRevision,
    PromptFragment,
    PromptFragmentRevision,
)
from tyrantera.identity.access import Access, visible_harnesses
from tyrantera.identity.models import User

MAX_FRAGMENTS = 200


async def verify_copies(session: AsyncSession, access: Access, config: HarnessConfig) -> None:
    """Refuse a configuration whose fragments are not what this workspace has under that name."""
    copies = config.instructions.fragments
    if not copies:
        return
    key = tuple_(PromptFragment.name, PromptFragmentRevision.number)
    rows = await session.execute(
        select(PromptFragment.name, PromptFragmentRevision.number, PromptFragmentRevision.text)
        .join(PromptFragmentRevision, PromptFragmentRevision.fragment_id == PromptFragment.id)
        .where(
            PromptFragment.workspace_id == access.workspace.id,
            key.in_([(c.name, c.revision) for c in copies]),
        )
    )
    originals = {(name, number): text for name, number, text in rows}
    for index, copy in enumerate(copies):
        original = originals.get((copy.name, copy.revision))
        if original != copy.text:
            problem = "is not in this workspace" if original is None else "has a different text"
            raise Invalid(
                f"Revision {copy.revision} of the fragment “{copy.name}” {problem}.",
                code="fragment_mismatch",
                details={"path": f"instructions.fragments[{index}]"},
            )


def _check(text: str) -> None:
    if fragment_uses(text):
        raise Invalid("A fragment cannot use another fragment.", code="fragment_nested")
    _, malformed = placeholders(text)
    if malformed:
        raise Invalid(
            f"{malformed[0]} is not a variable. Use lowercase letters, digits and underscores.",
            code="placeholder_malformed",
        )


def _record(
    session: AsyncSession, access: Access, row: PromptFragment, action: str, **details: Any
) -> None:
    audit.record(
        session,
        workspace_id=access.workspace.id,
        actor_id=access.user.id,
        action=action,
        target_type="prompt_fragment",
        target_id=row.id,
        target_label=row.name,
        **details,
    )


async def get(
    session: AsyncSession, access: Access, name: str, *, lock: bool = False
) -> PromptFragment:
    query = select(PromptFragment).where(
        PromptFragment.workspace_id == access.workspace.id, PromptFragment.name == name
    )
    row = await session.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise NotFound("There is no such fragment.")
    return row


def _revision(
    access: Access, row: PromptFragment, text: str, message: str
) -> PromptFragmentRevision:
    return PromptFragmentRevision(
        fragment_id=row.id,
        number=row.head_revision,
        text=text,
        message=message,
        author_id=access.user.id,
    )


async def create(
    session: AsyncSession, access: Access, *, name: str, description: str, text: str
) -> PromptFragment:
    _check(text)
    count = await session.scalar(
        select(func.count()).where(PromptFragment.workspace_id == access.workspace.id)
    )
    if (count or 0) >= MAX_FRAGMENTS:
        raise Conflict(
            f"A workspace can have {MAX_FRAGMENTS} fragments.", code="too_many_fragments"
        )
    row = PromptFragment(
        workspace_id=access.workspace.id,
        name=name,
        description=description,
        head_revision=1,
        created_by=access.user.id,
    )
    session.add(row)
    try:
        await session.flush()
    except IntegrityError as error:
        raise Conflict("This name is taken. Choose another.", code="name_taken") from error
    session.add(_revision(access, row, text, "Created"))
    _record(session, access, row, "fragment.created")
    return row


async def save(
    session: AsyncSession,
    access: Access,
    name: str,
    *,
    text: str,
    message: str,
    base_revision: int,
) -> PromptFragment:
    """Append a revision. Harnesses keep the one they have until someone updates them."""
    _check(text)
    row = await get(session, access, name, lock=True)
    if row.archived_at is not None:
        raise Conflict("This fragment is archived. Restore it to make changes.", code="archived")
    if row.head_revision != base_revision:
        raise Conflict(
            f"This fragment is now at revision {row.head_revision}. "
            f"Your changes started from revision {base_revision}.",
            code="revision_conflict",
            details={"head_revision": row.head_revision, "base_revision": base_revision},
        )
    head = await session.scalar(
        select(PromptFragmentRevision.text).where(
            PromptFragmentRevision.fragment_id == row.id,
            PromptFragmentRevision.number == row.head_revision,
        )
    )
    if head != text:
        row.head_revision += 1
        session.add(_revision(access, row, text, message))
        _record(session, access, row, "fragment.changed", revision=row.head_revision)
    return row


async def update(
    session: AsyncSession,
    access: Access,
    name: str,
    *,
    description: str | None,
    archived: bool | None,
) -> PromptFragment:
    row = await get(session, access, name, lock=True)
    if archived is not None and archived != (row.archived_at is not None):
        row.archived_at = func.clock_timestamp() if archived else None
        _record(session, access, row, "fragment.archived" if archived else "fragment.unarchived")
    if description is not None and description != row.description:
        row.description = description
        _record(session, access, row, "fragment.described")
    return row


async def latest(
    session: AsyncSession, access: Access, name: str | None = None
) -> list[tuple[PromptFragment, PromptFragmentRevision, str]]:
    """Each fragment with its latest revision and the name of who wrote it."""
    query = (
        select(PromptFragment, PromptFragmentRevision, User.name)
        .join(
            PromptFragmentRevision,
            (PromptFragmentRevision.fragment_id == PromptFragment.id)
            & (PromptFragmentRevision.number == PromptFragment.head_revision),
        )
        .join(User, User.id == PromptFragmentRevision.author_id)
        .where(PromptFragment.workspace_id == access.workspace.id)
        .order_by(PromptFragment.name)
    )
    if name is not None:
        query = query.where(PromptFragment.name == name)
    return [(row, revision, author) for row, revision, author in await session.execute(query)]


async def revisions(
    session: AsyncSession, row: PromptFragment, *, before: int | None, limit: int
) -> list[tuple[PromptFragmentRevision, str]]:
    query = (
        select(PromptFragmentRevision, User.name)
        .join(User, User.id == PromptFragmentRevision.author_id)
        .where(PromptFragmentRevision.fragment_id == row.id)
        .order_by(PromptFragmentRevision.number.desc())
        .limit(limit)
    )
    if before is not None:
        query = query.where(PromptFragmentRevision.number < before)
    return [(revision, author) for revision, author in await session.execute(query)]


async def users(
    session: AsyncSession, access: Access
) -> dict[str, list[tuple[uuid.UUID, str, int]]]:
    """By fragment name: harnesses whose latest revision has it, and which revision of it.

    Only those that this person may see.
    """
    copies = HarnessRevision.config["instructions"]["fragments"]
    rows = await session.execute(
        select(Harness.id, Harness.name, copies)
        .join(
            HarnessRevision,
            (HarnessRevision.harness_id == Harness.id)
            & (HarnessRevision.number == Harness.head_revision),
        )
        .where(
            Harness.workspace_id == access.workspace.id,
            Harness.id.in_(visible_harnesses(access)),
            Harness.archived_at.is_(None),
        )
        .order_by(Harness.name, Harness.id)
    )
    found: dict[str, list[tuple[uuid.UUID, str, int]]] = {}
    for id_, harness, fragments in rows:
        # Null in configurations saved before fragments existed. Not left to the query, which would
        # then read every revision ever saved.
        for copy in fragments or []:
            found.setdefault(copy["name"], []).append((id_, harness, copy["revision"]))
    return found
