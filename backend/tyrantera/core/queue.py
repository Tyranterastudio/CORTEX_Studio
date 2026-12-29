"""Work that survives a restart. The rows that describe it are the queue.

Why it works this way is in docs/adr/0008-durable-work.md.
"""

import asyncio
import contextlib
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

from sqlalchemy import Boolean, ColumnElement, DateTime, Integer, func, or_, select, true, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from tyrantera.core.db import IdMixin

logger = logging.getLogger(__name__)

RENEW_SECONDS = 5
LOOK_SECONDS = 3
# Without a sign of life for this long, another process may take the work.
LOST_AFTER = timedelta(seconds=60)
# A process that cannot reach the database stops well before that.
GIVE_UP_SECONDS = 40
MAX_ATTEMPTS = 3


class WorkMixin(IdMixin):
    """The columns that make a table a queue."""

    # Which process has it, by a random id for each time it is taken. Null while it waits.
    owner: Mapped[uuid.UUID | None]
    # Kept fresh by the owner. A stale one means that its process is gone.
    heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # How often it was taken. Given back in order does not count.
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # A tool that can change something was about to be called, so it must not be done again.
    acted: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class LeaseLost(Exception):
    """Someone else has this work now, or it was stopped. Nothing more may be written about it."""


class Lease:
    """The right to do one piece of work, for as long as it is renewed."""

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        table: type[WorkMixin],
        unfinished: ColumnElement[bool],
        work_id: uuid.UUID,
        owner: uuid.UUID,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._table = table
        self.work_id = work_id
        # Belongs in the WHERE of every write about this work. No row then means: lost.
        self.mine = (table.id == work_id) & (table.owner == owner) & unfinished

    async def _set(self, **values: object) -> bool:
        async with self._sessionmaker() as session:
            kept = await session.scalar(
                update(self._table).where(self.mine).values(**values).returning(self._table.id)
            )
            await session.commit()
        return kept is not None

    async def acting(self) -> None:
        """Write down that something may change from here on. Raises if that cannot be done."""
        if not await self._set(acted=True):
            raise LeaseLost

    async def give_back(self) -> None:
        await self._set(owner=None, attempts=self._table.attempts - 1)

    async def renew(self) -> None:
        """Returns once the lease is lost, or might be."""
        renewed = time.monotonic()
        while time.monotonic() - renewed < GIVE_UP_SECONDS:
            await asyncio.sleep(RENEW_SECONDS)
            asked = time.monotonic()
            try:
                async with asyncio.timeout(RENEW_SECONDS):
                    if not await self._set(heartbeat_at=func.now()):
                        return
                renewed = asked
            except Exception:
                logger.exception("work could not be renewed")


class Queue[Work: WorkMixin]:
    """Takes work from one table and does up to `places` pieces of it at once in this process.

    `do` finishes the work itself, with a write that checks `lease.mine`. Work it leaves unfinished
    is taken again later. It is also given work that must not be repeated, which it has to end:
    `exhausted` tells.
    """

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        table: type[Work],
        *,
        unfinished: ColumnElement[bool],
        order: ColumnElement[datetime],
        do: Callable[[Work, Lease], Awaitable[None]],
        places: int,
        ready: Callable[[], ColumnElement[bool]] = true,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._table = table
        self._unfinished = unfinished
        self._order = order
        self._do = do
        self._places = places
        self._ready = ready
        self._added = asyncio.Event()
        self._tasks: dict[uuid.UUID, asyncio.Task[None]] = {}

    def added(self) -> None:
        """There is work, or a place for it, so look now."""
        self._added.set()

    def cancel(self, work_id: uuid.UUID) -> None:
        """Stop work that was just marked as ended. Other processes notice when they renew."""
        if task := self._tasks.get(work_id):
            task.cancel()

    async def run(self) -> None:
        """Look for work until cancelled. What is going on then is given back."""
        try:
            while True:
                self._added.clear()
                try:
                    while len(self._tasks) < self._places and await self._taken():
                        pass
                except Exception:
                    logger.exception("could not look for work")
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._added.wait(), timeout=LOOK_SECONDS)
        finally:
            tasks = list(self._tasks.values())
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _taken(self) -> bool:
        taking = asyncio.create_task(self._take())
        try:
            return await asyncio.shield(taking)
        except asyncio.CancelledError:
            # The database may already have given it out, and only started work is given back.
            await asyncio.gather(taking, return_exceptions=True)
            raise

    async def _take(self) -> bool:
        table = self._table
        free = or_(table.owner.is_(None), table.heartbeat_at < func.now() - LOST_AFTER)
        first = (
            select(table.id)
            .where(self._unfinished, free, self._ready())
            .order_by(self._order, table.id)
            .limit(1)
            .with_for_update(skip_locked=True)
            .scalar_subquery()
        )
        owner = uuid.uuid4()
        async with self._sessionmaker() as session:
            work = await session.scalar(
                update(table)
                .where(table.id == first)
                .values(owner=owner, heartbeat_at=func.now(), attempts=table.attempts + 1)
                .returning(table)
            )
            await session.commit()
        if work is None:
            return False
        lease = Lease(self._sessionmaker, table, self._unfinished, work.id, owner)
        # `do` runs up to its first wait here, so that `ready` can already count this work.
        loop = asyncio.get_running_loop()
        task = asyncio.Task(self._hold(work, lease), loop=loop, eager_start=True)
        self._tasks[work.id] = task

        def ended(done: asyncio.Task[None]) -> None:
            if self._tasks.get(work.id) is done:
                del self._tasks[work.id]
            self.added()
            if not done.cancelled() and (error := done.exception()):
                logger.error("work was left unfinished", exc_info=error)

        task.add_done_callback(ended)
        return True

    async def _doing(self, work: Work, lease: Lease) -> None:
        await self._do(work, lease)

    async def _hold(self, work: Work, lease: Lease) -> None:
        loop = asyncio.get_running_loop()
        doing = asyncio.Task(self._doing(work, lease), loop=loop, eager_start=True)
        renewing = asyncio.create_task(lease.renew())
        try:
            await asyncio.wait({doing, renewing}, return_when=asyncio.FIRST_COMPLETED)
            if doing.done():
                doing.result()
        except LeaseLost:
            pass
        except asyncio.CancelledError:
            doing.cancel()
            await asyncio.gather(doing, return_exceptions=True)
            # Changes nothing if the work has ended, or belongs to someone else.
            await asyncio.shield(lease.give_back())
            raise
        finally:
            for task in (doing, renewing):
                task.cancel()
            await asyncio.gather(doing, renewing, return_exceptions=True)


def exhausted(work: WorkMixin) -> str | None:
    """Why this work may not be done again, after an earlier process did not end it."""
    if work.acted:
        return (
            "The server stopped after a tool that can change something was called. It was not run "
            "again, because that could repeat the change."
        )
    if work.attempts > MAX_ATTEMPTS:
        return f"The server stopped {MAX_ATTEMPTS} times while this was going on."
    return None
