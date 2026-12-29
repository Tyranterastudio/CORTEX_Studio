import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Select, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from tyrantera.audit import service as audit
from tyrantera.core.errors import Conflict, NotFound
from tyrantera.core.pagination import decode_cursor
from tyrantera.harness.domain.config import HarnessConfig, load_config
from tyrantera.harness.domain.diff import Change, diff
from tyrantera.harness.domain.validation import Severity, validate
from tyrantera.harness.fragments import verify_copies
from tyrantera.harness.models import Harness, HarnessRevision
from tyrantera.identity.access import Access, harness_roles, visible_harnesses
from tyrantera.identity.models import Membership, Role, User


def content_hash(config: dict[str, Any]) -> str:
    encoded = json.dumps(config, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _revision(
    access: Access,
    harness: Harness,
    config: HarnessConfig,
    *,
    message: str,
    restored_from: int | None = None,
) -> HarnessRevision:
    canonical = config.canonical()
    issues = validate(config)
    errors = sum(i.severity == Severity.error for i in issues)
    return HarnessRevision(
        workspace_id=harness.workspace_id,
        harness_id=harness.id,
        number=harness.head_revision,
        schema_version=config.schema_version,
        config=canonical,
        content_hash=content_hash(canonical),
        message=message,
        restored_from=restored_from,
        error_count=errors,
        warning_count=len(issues) - errors,
        author_id=access.user.id,
    )


def record(
    session: AsyncSession, access: Access, harness: Harness, action: str, **details: Any
) -> None:
    audit.record(
        session,
        workspace_id=access.workspace.id,
        actor_id=access.user.id,
        action=action,
        target_type="harness",
        target_id=harness.id,
        target_label=harness.name,
        **details,
    )


async def create(
    session: AsyncSession,
    access: Access,
    *,
    name: str,
    description: str,
    config: HarnessConfig,
    project_id: uuid.UUID | None = None,
) -> Harness:
    await verify_copies(session, access, config)
    harness = Harness(
        workspace_id=access.workspace.id,
        project_id=project_id,
        name=name,
        description=description,
        head_revision=1,
        created_by=access.user.id,
    )
    session.add(harness)
    await session.flush()
    session.add(_revision(access, harness, config, message="Created"))
    record(session, access, harness, "harness.created")
    return harness


def _scoped(access: Access, harness_id: uuid.UUID) -> Select[Harness]:
    return select(Harness).where(
        Harness.id == harness_id,
        Harness.workspace_id == access.workspace.id,
        Harness.id.in_(visible_harnesses(access)),
    )


def _locked(access: Access, harness_id: uuid.UUID) -> Select[Harness]:
    # populate_existing: the row may already be in this session, read before the lock was held.
    return _scoped(access, harness_id).with_for_update().execution_options(populate_existing=True)


async def get(
    session: AsyncSession, access: Access, harness_id: uuid.UUID, *, lock: bool = False
) -> Harness:
    query = _locked if lock else _scoped
    harness = await session.scalar(query(access, harness_id))
    if harness is None:
        raise NotFound("Harness not found.")
    return harness


async def get_for_update(session: AsyncSession, access: Access, harness_id: uuid.UUID) -> Harness:
    harness = await get(session, access, harness_id, lock=True)
    if harness.archived_at is not None:
        raise Conflict("This harness is archived. Restore it to make changes.", code="archived")
    return harness


async def list_page(
    session: AsyncSession,
    access: Access,
    *,
    search: str,
    archived: bool,
    cursor: str | None,
    limit: int,
    project_id: uuid.UUID | None = None,
) -> list[tuple[Harness, HarnessRevision, Role]]:
    roles = (
        harness_roles()
        .where(Membership.workspace_id == access.workspace.id, Membership.user_id == access.user.id)
        .subquery()
    )
    query = (
        select(Harness, HarnessRevision, roles.c.role)
        .join(roles, roles.c.harness_id == Harness.id)
        .join(
            HarnessRevision,
            (HarnessRevision.harness_id == Harness.id)
            & (HarnessRevision.number == Harness.head_revision),
        )
        .where(
            Harness.workspace_id == access.workspace.id,
            Harness.archived_at.is_not(None) if archived else Harness.archived_at.is_(None),
        )
        .order_by(Harness.updated_at.desc(), Harness.id.desc())
        .limit(limit)
    )
    if project_id is not None:
        query = query.where(Harness.project_id == project_id)
    if search:
        query = query.where(Harness.name.icontains(search, autoescape=True))
    if cursor:
        query = query.where(tuple_(Harness.updated_at, Harness.id) < decode_cursor(cursor))
    return [(h, r, Role(role)) for h, r, role in await session.execute(query)]


async def update_details(
    session: AsyncSession,
    access: Access,
    harness_id: uuid.UUID,
    *,
    name: str | None,
    description: str | None,
) -> Harness:
    harness = await get_for_update(session, access, harness_id)
    changed: list[str] = []
    if name is not None and name != harness.name:
        harness.name = name
        changed.append("name")
    if description is not None and description != harness.description:
        harness.description = description
        changed.append("description")
    if changed:
        harness.updated_at = datetime.now(UTC)
        record(session, access, harness, "harness.updated", fields=changed)
    return harness


async def set_archived(
    session: AsyncSession, access: Access, harness_id: uuid.UUID, archived: bool
) -> Harness:
    harness = await get(session, access, harness_id, lock=True)
    if (harness.archived_at is not None) != archived:
        harness.archived_at = datetime.now(UTC) if archived else None
        record(session, access, harness, "harness.archived" if archived else "harness.unarchived")
    return harness


async def get_revision(session: AsyncSession, harness: Harness, number: int) -> HarnessRevision:
    revision = await session.scalar(
        select(HarnessRevision).where(
            HarnessRevision.harness_id == harness.id, HarnessRevision.number == number
        )
    )
    if revision is None:
        raise NotFound(f"Revision {number} not found.")
    return revision


async def list_revisions(
    session: AsyncSession, harness: Harness, *, before: int | None, limit: int
) -> list[tuple[HarnessRevision, str]]:
    query = (
        select(HarnessRevision, User.name)
        .join(User, User.id == HarnessRevision.author_id)
        .where(HarnessRevision.harness_id == harness.id)
        .order_by(HarnessRevision.number.desc())
        .limit(limit)
    )
    if before is not None:
        query = query.where(HarnessRevision.number < before)
    return [(r, name) for r, name in await session.execute(query)]


async def save_config(
    session: AsyncSession,
    access: Access,
    harness_id: uuid.UUID,
    *,
    config: HarnessConfig,
    base_revision: int,
    message: str,
    restored_from: int | None = None,
) -> tuple[Harness, HarnessRevision]:
    """Append a revision. `base_revision` must be the latest, or someone else saved first."""
    harness = await get_for_update(session, access, harness_id)
    if harness.head_revision != base_revision:
        raise Conflict(
            f"This harness is now at revision {harness.head_revision}. "
            f"Your changes started from revision {base_revision}.",
            code="revision_conflict",
            details={"head_revision": harness.head_revision, "base_revision": base_revision},
        )
    head = await get_revision(session, harness, harness.head_revision)
    canonical = config.canonical()
    # Compared after loading, because fields added since the head was saved change its stored form.
    previous = load_config(head.config).canonical()
    if canonical == previous:
        return harness, head
    await verify_copies(session, access, config)

    changed = sorted({c.module.value for c in diff(previous, canonical)})
    harness.head_revision += 1
    harness.updated_at = datetime.now(UTC)
    revision = _revision(access, harness, config, message=message, restored_from=restored_from)
    session.add(revision)
    await session.flush()
    record(
        session,
        access,
        harness,
        "harness.revision_restored" if restored_from else "harness.config_changed",
        revision=revision.number,
        modules=changed,
        **({"restored_from": restored_from} if restored_from else {}),
    )
    return harness, revision


async def restore_revision(
    session: AsyncSession,
    access: Access,
    harness_id: uuid.UUID,
    number: int,
    *,
    base_revision: int,
) -> tuple[Harness, HarnessRevision]:
    harness = await get(session, access, harness_id)
    source = await get_revision(session, harness, number)
    return await save_config(
        session,
        access,
        harness_id,
        config=load_config(source.config),
        base_revision=base_revision,
        message=f"Restored revision {number}",
        restored_from=number,
    )


async def compare(session: AsyncSession, harness: Harness, before: int, after: int) -> list[Change]:
    old = await get_revision(session, harness, before)
    new = await get_revision(session, harness, after)
    return diff(load_config(old.config).canonical(), load_config(new.config).canonical())
