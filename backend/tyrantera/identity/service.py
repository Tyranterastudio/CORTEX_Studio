import asyncio
import uuid
from datetime import UTC, datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from tyrantera.audit import service as audit
from tyrantera.core.config import Settings
from tyrantera.core.errors import Conflict, Forbidden, NotFound, TooManyRequests, Unauthenticated
from tyrantera.identity.access import Access
from tyrantera.identity.models import LoginFailure, Membership, Role, User, Workspace

_hasher = PasswordHasher()
# Verified against when the email is unknown, so both paths cost the same.
_DUMMY_HASH = _hasher.hash("no such account")


async def _hash(password: str) -> str:
    return await asyncio.to_thread(_hasher.hash, password)


async def _verify(hash_: str, password: str) -> bool:
    try:
        return await asyncio.to_thread(_hasher.verify, hash_, password)
    except (VerificationError, InvalidHashError):
        return False


async def register(
    session: AsyncSession, settings: Settings, *, email: str, name: str, password: str
) -> User:
    if not settings.allow_signup:
        raise Forbidden("Sign-up is turned off on this server.", code="signup_disabled")
    user = User(email=email.lower(), name=name, password_hash=await _hash(password))
    session.add(user)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise Conflict("An account with this email already exists.", code="email_taken") from exc
    await create_workspace(session, user, f"{name}'s workspace"[:80])
    return user


async def authenticate(
    session: AsyncSession, settings: Settings, *, email: str, password: str
) -> User:
    email = email.lower()
    # One at a time for each email, so that guesses sent together are all counted.
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(email, 0))))
    since = datetime.now(UTC) - timedelta(minutes=settings.login_window_minutes)
    failures = await session.scalar(
        select(func.count())
        .select_from(LoginFailure)
        .where(LoginFailure.email == email, LoginFailure.created_at > since)
    )
    if (failures or 0) >= settings.login_max_failures:
        raise TooManyRequests(
            f"Too many failed sign-ins. Try again in {settings.login_window_minutes} minutes."
        )
    user = await session.scalar(select(User).where(User.email == email))
    # Counted as failed until the password turns out right.
    await session.execute(delete(LoginFailure).where(LoginFailure.created_at <= since))
    session.add(LoginFailure(email=email))
    # Return the connection to the pool while argon2 runs.
    await session.commit()
    ok = await _verify(user.password_hash if user else _DUMMY_HASH, password)
    if user is None or not ok:
        raise Unauthenticated("Email or password is incorrect.", code="credentials_invalid")
    await session.execute(delete(LoginFailure).where(LoginFailure.email == email))
    return user


async def create_workspace(session: AsyncSession, user: User, name: str) -> Workspace:
    workspace = Workspace(name=name)
    session.add(workspace)
    await session.flush()
    session.add(Membership(workspace_id=workspace.id, user_id=user.id, role=Role.owner))
    audit.record(
        session,
        workspace_id=workspace.id,
        actor_id=user.id,
        action="workspace.created",
        target_type="workspace",
        target_id=workspace.id,
        target_label=name,
    )
    return workspace


async def list_workspaces(session: AsyncSession, user: User) -> list[tuple[Workspace, Role]]:
    rows = await session.execute(
        select(Workspace, Membership.role)
        .join(Membership, Membership.workspace_id == Workspace.id)
        .where(Membership.user_id == user.id)
        .order_by(Workspace.created_at)
    )
    return [(workspace, Role(role)) for workspace, role in rows]


async def rename_workspace(session: AsyncSession, access: Access, name: str) -> Workspace:
    previous, access.workspace.name = access.workspace.name, name
    _audit_workspace(session, access, "workspace.renamed", previous=previous)
    return access.workspace


def _audit_workspace(session: AsyncSession, access: Access, action: str, **details: str) -> None:
    audit.record(
        session,
        workspace_id=access.workspace.id,
        actor_id=access.user.id,
        action=action,
        target_type="workspace",
        target_id=access.workspace.id,
        target_label=access.workspace.name,
        **details,
    )


async def list_members(
    session: AsyncSession, workspace_id: uuid.UUID
) -> list[tuple[User, Membership]]:
    rows = await session.execute(
        select(User, Membership)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.workspace_id == workspace_id)
        .order_by(Membership.created_at)
    )
    return [(user, membership) for user, membership in rows]


async def _locked_members(
    session: AsyncSession, workspace_id: uuid.UUID
) -> dict[uuid.UUID, Membership]:
    """Lock the workspace's memberships so two requests cannot both remove the last owner."""
    await session.execute(
        select(Workspace.id).where(Workspace.id == workspace_id).with_for_update()
    )
    rows = await session.scalars(
        select(Membership)
        .where(Membership.workspace_id == workspace_id)
        .execution_options(populate_existing=True)
    )
    return {m.user_id: m for m in rows}


def _guard_owner_change(
    access: Access, members: dict[uuid.UUID, Membership], target: Membership, new: Role | None
) -> None:
    actor = members.get(access.user.id)
    actor_is_owner = actor is not None and actor.role == Role.owner
    if (target.role == Role.owner or new == Role.owner) and not actor_is_owner:
        raise Forbidden("Only an owner can add, change or remove an owner.")
    owners = sum(m.role == Role.owner for m in members.values())
    if target.role == Role.owner and new != Role.owner and owners == 1:
        raise Conflict("A workspace needs at least one owner.", code="last_owner")


async def add_member(
    session: AsyncSession, access: Access, *, email: str, role: Role
) -> tuple[User, Membership]:
    members = await _locked_members(session, access.workspace.id)
    user = await session.scalar(select(User).where(User.email == email.lower()))
    if user is None:
        raise NotFound("No account uses this email. Ask them to sign up first.", code="no_account")
    if user.id in members:
        raise Conflict("This person is already a member.", code="already_member")
    membership = Membership(workspace_id=access.workspace.id, user_id=user.id, role=role)
    actor = members.get(access.user.id)
    if role == Role.owner and (actor is None or actor.role != Role.owner):
        raise Forbidden("Only an owner can add, change or remove an owner.")
    session.add(membership)
    await session.flush()
    _audit_member(session, access, user, "member.added", role=role)
    return user, membership


async def change_role(
    session: AsyncSession, access: Access, user_id: uuid.UUID, role: Role
) -> tuple[User, Membership]:
    members = await _locked_members(session, access.workspace.id)
    membership = members.get(user_id)
    if membership is None:
        raise NotFound("Member not found.")
    _guard_owner_change(access, members, membership, role)
    user = await session.get_one(User, user_id)
    previous, membership.role = membership.role, role
    _audit_member(session, access, user, "member.role_changed", previous=previous, role=role)
    return user, membership


async def remove_member(session: AsyncSession, access: Access, user_id: uuid.UUID) -> None:
    members = await _locked_members(session, access.workspace.id)
    membership = members.get(user_id)
    if membership is None:
        raise NotFound("Member not found.")
    _guard_owner_change(access, members, membership, None)
    user = await session.get_one(User, user_id)
    await session.delete(membership)
    _audit_member(session, access, user, "member.removed", role=membership.role)


def _audit_member(
    session: AsyncSession, access: Access, user: User, action: str, **details: str
) -> None:
    audit.record(
        session,
        workspace_id=access.workspace.id,
        actor_id=access.user.id,
        action=action,
        target_type="user",
        target_id=user.id,
        target_label=user.email,
        **details,
    )
