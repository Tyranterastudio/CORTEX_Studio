"""Keys that let an application run one stage of one harness, and nothing else."""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from tyrantera.core.db import SessionDep
from tyrantera.core.errors import NotFound, Unauthenticated
from tyrantera.core.rate import RateLimit
from tyrantera.harness.models import AccessKey, Harness

# Says what it is, so that a leaked one can be found and recognised.
PREFIX = "tyr_"
# Often enough to see that a key is in use, without a write for every run.
_USED_EVERY = timedelta(minutes=1)
_CHALLENGE = {"WWW-Authenticate": "Bearer"}


def new_secret() -> str:
    return PREFIX + secrets.token_urlsafe(32)


def digest(secret: str) -> str:
    # A key has 256 random bits, so unlike a password it needs no slow hash.
    return hashlib.sha256(secret.encode()).hexdigest()


async def _resolve(session: AsyncSession, secret: str) -> AccessKey:
    key = await session.scalar(select(AccessKey).where(AccessKey.key_hash == digest(secret)))
    if key is None:
        raise Unauthenticated("This access key is not known here.", headers=_CHALLENGE)
    if key.revoked_at is not None:
        raise Unauthenticated("This access key was revoked.", headers=_CHALLENGE)
    now = datetime.now(UTC)
    if key.expires_at is not None and key.expires_at <= now:
        raise Unauthenticated("This access key has expired.", headers=_CHALLENGE)
    await session.execute(
        update(AccessKey)
        .where(
            AccessKey.id == key.id,
            or_(AccessKey.last_used_at.is_(None), AccessKey.last_used_at < now - _USED_EVERY),
        )
        .values(last_used_at=now)
        .execution_options(synchronize_session=False)
    )
    await session.commit()
    return key


_bearer = HTTPBearer(
    auto_error=False, scheme_name="Access key", description="Made under Releases in a harness."
)


async def called_with(
    harness_id: uuid.UUID,
    session: SessionDep,
    request: Request,
    given: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> tuple[AccessKey, Harness]:
    """The key of the call and the harness it is for. A session cookie is not looked at."""
    if given is None:
        raise Unauthenticated(
            "Send an access key, as `Authorization: Bearer tyr_…`.", headers=_CHALLENGE
        )
    key = await _resolve(session, given.credentials)
    if key.harness_id != harness_id:
        raise NotFound("This access key is for another harness.")
    rate: RateLimit = request.app.state.access_key_rate
    rate.count(key.id, key.runs_per_minute)
    harness = await session.scalar(
        select(Harness).where(
            Harness.id == key.harness_id, Harness.workspace_id == key.workspace_id
        )
    )
    if harness is None:
        raise NotFound("Harness not found.")
    return key, harness


CalledWith = Annotated[tuple[AccessKey, Harness], Depends(called_with)]
