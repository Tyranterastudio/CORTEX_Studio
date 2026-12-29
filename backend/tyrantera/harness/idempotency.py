"""Calls that an application may repeat without running them twice.

Why it stores what it stores is in docs/adr/0007-idempotent-calls.md.
"""

import asyncio
import hashlib
import hmac
import json
import logging
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from pydantic import BaseModel
from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tyrantera.core.errors import AppError, Conflict, Invalid
from tyrantera.core.vault import CannotOpen, LocalVault, Sealed, Vault
from tyrantera.harness.access_keys import Caller
from tyrantera.harness.models import BackgroundRun, IdempotentCall
from tyrantera.harness.runtime.engine import RunState
from tyrantera.harness.runtime.runner import ResultEvent

logger = logging.getLogger(__name__)

KEPT = timedelta(hours=24)
SWEEP_SECONDS = 300
RENEW_SECONDS = 5
# Without a sign of life for this long, the process that ran the call is gone.
LOST_AFTER = timedelta(seconds=60)


class AnswerUnreadable(AppError):
    status = 410
    code = "answer_unreadable"


def _hash(caller: Caller, purpose: str, text: str) -> str:
    """Keyed with the access key, which is not in the database, so nobody can try out guesses."""
    message = f"{purpose}:{text}".encode()
    return hmac.new(caller.secret.encode(), message, hashlib.sha256).hexdigest()


def _own_vault(caller: Caller) -> Vault:
    """For a server without a vault: a key that only whoever holds the access key can derive."""
    return LocalVault([hmac.digest(caller.secret.encode(), b"answer", "sha256")])


@dataclass(frozen=True)
class Claim:
    """The right to run one call. Repeats of it are refused for as long as this is held."""

    id: uuid.UUID
    sessionmaker: async_sessionmaker[AsyncSession]
    vault: Vault
    render: Callable[[ResultEvent], BaseModel]

    @asynccontextmanager
    async def held(self) -> AsyncIterator[None]:
        renewing = asyncio.create_task(self._renew())
        try:
            yield
        finally:
            renewing.cancel()
            await asyncio.gather(renewing, return_exceptions=True)

    async def _renew(self) -> None:
        while True:
            await asyncio.sleep(RENEW_SECONDS)
            try:
                async with asyncio.timeout(RENEW_SECONDS), self.sessionmaker() as session:
                    await session.execute(
                        update(IdempotentCall)
                        .where(IdempotentCall.id == self.id)
                        .values(alive_at=func.now())
                    )
                    await session.commit()
            except Exception:
                logger.exception("idempotent call could not be renewed")

    async def settle(self, session: AsyncSession, result: ResultEvent) -> None:
        """Keep the answer for repeats. The caller commits, together with the record of the run."""
        if result.run.status == RunState.cancelled:
            # The server is stopping. Nobody wants that answer again, so a repeat may run.
            await session.execute(delete(IdempotentCall).where(IdempotentCall.id == self.id))
            return
        await self.keep(session, self.render(result))

    async def keep(self, session: AsyncSession, answer: BaseModel) -> bool:
        """Store what repeats get. False when another call has taken this over meanwhile."""
        sealed = await self.vault.seal(answer.model_dump_json(), self.id.bytes)
        kept = await session.scalar(
            update(IdempotentCall)
            .where(IdempotentCall.id == self.id)
            .values(key_id=sealed.key_id, sealed=sealed.data)
            .returning(IdempotentCall.id)
        )
        return kept is not None

    async def release(self) -> None:
        """The call was refused before it ran, so a repeat may run."""
        try:
            async with self.sessionmaker() as session:
                await session.execute(delete(IdempotentCall).where(IdempotentCall.id == self.id))
                await session.commit()
        except Exception:
            # It frees itself after LOST_AFTER, and the reason for the refusal matters more.
            logger.exception("idempotent call could not be released")


async def claim(
    session: AsyncSession,
    sessionmaker: async_sessionmaker[AsyncSession],
    server_vault: Vault | None,
    caller: Caller,
    idempotency_key: str,
    body: BaseModel,
    render: Callable[[ResultEvent], BaseModel],
) -> Claim | dict[str, Any]:
    """The right to run this call, or the answer that it already got."""
    own_vault = _own_vault(caller)
    key_hash = _hash(caller, "key", idempotency_key)
    # As the server reads it, so spacing and the order of fields make no difference.
    given = body.model_dump(mode="json")
    if not given.get("background"):
        # Servers from before this field existed did not hash it, and their answers still count.
        given.pop("background", None)
    fields = json.dumps(given, sort_keys=True)
    body_hash = await asyncio.to_thread(_hash, caller, "body", fields)

    call_id = uuid.uuid4()
    fresh = insert(IdempotentCall).values(
        id=call_id,
        access_key_id=caller.key.id,
        key_hash=key_hash,
        body_hash=body_hash,
        created_at=func.now(),
        alive_at=func.now(),
    )
    new = fresh.excluded
    lost = and_(
        IdempotentCall.sealed.is_(None),
        IdempotentCall.alive_at < func.now() - LOST_AFTER,
        IdempotentCall.body_hash == new.body_hash,
    )
    # One statement, so of calls that arrive together exactly one gets a row back.
    won = await session.scalar(
        fresh.on_conflict_do_update(
            index_elements=[IdempotentCall.access_key_id, IdempotentCall.key_hash],
            set_={
                "id": new.id,
                "body_hash": new.body_hash,
                "created_at": new.created_at,
                "alive_at": new.alive_at,
                "key_id": None,
                "sealed": None,
            },
            where=or_(IdempotentCall.created_at < func.now() - KEPT, lost),
        ).returning(IdempotentCall.id)
    )
    await session.commit()
    if won is not None:
        return Claim(won, sessionmaker, server_vault or own_vault, render)

    row = await session.scalar(
        select(IdempotentCall).where(
            IdempotentCall.access_key_id == caller.key.id, IdempotentCall.key_hash == key_hash
        )
    )
    await session.commit()
    if row is not None and row.body_hash != body_hash:
        raise Invalid(
            "This Idempotency-Key was used for a call with another body. Use a new one.",
            code="idempotency_key_reused",
        )
    # No row means that the other call was refused a moment ago, after this one had lost to it.
    if row is None or row.sealed is None or row.key_id is None:
        raise Conflict(
            "The first call with this Idempotency-Key is still going. Ask again for its answer.",
            code="call_in_progress",
        )
    for vault in (server_vault, own_vault):
        if vault is not None and vault.has_key(row.key_id):
            try:
                stored: dict[str, Any] = json.loads(
                    await vault.open(Sealed(row.key_id, row.sealed), row.id.bytes)
                )
                return stored
            except CannotOpen:
                break
    raise AnswerUnreadable(
        "This call has run, but the server can no longer read its answer. It was not run again."
    )


async def sweep(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    """Delete answers whose time is up, also when nobody calls any more."""
    while True:
        try:
            async with sessionmaker() as session:
                await session.execute(
                    delete(IdempotentCall).where(IdempotentCall.created_at < func.now() - KEPT)
                )
                await session.execute(
                    delete(BackgroundRun).where(BackgroundRun.ended_at < func.now() - KEPT)
                )
                await session.commit()
        except Exception:
            logger.exception("old answers could not be deleted")
        await asyncio.sleep(SWEEP_SECONDS)
