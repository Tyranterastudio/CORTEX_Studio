"""The queue itself, on a table of its own. Several queues on one table stand for processes."""

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import String, func, literal, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from tests.conftest import DATABASE_URL
from tyrantera.core import queue
from tyrantera.core.db import make_engine, make_sessionmaker
from tyrantera.core.queue import Lease, LeaseLost, Queue, WorkMixin, exhausted


class Own(DeclarativeBase):
    pass


class Job(WorkMixin, Own):
    __tablename__ = "queue_test_jobs"
    __table_args__ = {"prefixes": ["UNLOGGED"]}  # noqa: RUF012

    status: Mapped[str] = mapped_column(String(20), default="open")


@pytest.fixture
async def maker() -> AsyncIterator[async_sessionmaker]:
    engine = make_engine(DATABASE_URL)
    async with engine.begin() as connection:
        await connection.run_sync(Own.metadata.drop_all)
        await connection.run_sync(Own.metadata.create_all)
    yield make_sessionmaker(engine)
    async with engine.begin() as connection:
        await connection.run_sync(Own.metadata.drop_all)
    await engine.dispose()


async def add(maker: async_sessionmaker, count: int = 1, **values: object) -> list[uuid.UUID]:
    jobs = [Job(heartbeat_at=func.now(), **values) for _ in range(count)]
    async with maker() as session:
        session.add_all(jobs)
        await session.commit()
    return [job.id for job in jobs]


async def read(maker: async_sessionmaker, job_id: uuid.UUID) -> Job:
    async with maker() as session:
        return await session.get_one(Job, job_id)


async def finish(maker: async_sessionmaker, lease: Lease) -> None:
    async with maker() as session:
        ended = await session.scalar(
            update(Job).where(lease.mine).values(status="done").returning(Job.id)
        )
        await session.commit()
    if ended is None:
        raise LeaseLost


@asynccontextmanager
async def process(maker: async_sessionmaker, do, places: int = 2, **more) -> AsyncIterator[Queue]:
    jobs = Queue(
        maker,
        Job,
        unfinished=Job.status == "open",
        order=Job.heartbeat_at,
        do=do,
        places=places,
        **more,
    )
    task = asyncio.create_task(jobs.run())
    try:
        yield jobs
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def until(condition) -> None:
    async with asyncio.timeout(10):
        while not await condition():  # noqa: ASYNC110
            await asyncio.sleep(0.02)


async def all_done(maker: async_sessionmaker) -> bool:
    async with maker() as session:
        return not await session.scalar(
            select(func.count()).select_from(Job).where(Job.status == "open")
        )


@pytest.fixture
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(queue, "RENEW_SECONDS", 0.05)
    monkeypatch.setattr(queue, "LOOK_SECONDS", 0.05)


async def test_several_processes_do_each_job_once(maker: async_sessionmaker, quick: None) -> None:
    ids = await add(maker, 30)
    seen: list[uuid.UUID] = []
    going = 0
    most = 0

    async def do(job: Job, lease: Lease) -> None:
        nonlocal going, most
        seen.append(job.id)
        going += 1
        most = max(most, going)
        await asyncio.sleep(0.01)
        going -= 1
        await finish(maker, lease)

    async with process(maker, do), process(maker, do), process(maker, do):
        await until(lambda: all_done(maker))
    assert sorted(seen) == sorted(ids)
    assert most <= 6


async def test_what_was_just_taken_counts_for_what_is_taken_next(
    maker: async_sessionmaker, quick: None
) -> None:
    """`ready` can hold work back because of what is going on, also at the very start."""
    await add(maker, 6)
    going = most = 0
    both = asyncio.Event()

    async def do(job: Job, lease: Lease) -> None:
        nonlocal going, most
        going += 1
        most = max(most, going)
        if going == 2:
            both.set()
        # The first ones stay until there are two, however slow the database is, and a bit longer,
        # in which a third could be taken by mistake.
        await asyncio.wait_for(both.wait(), 5)
        await asyncio.sleep(0.1)
        going -= 1
        await finish(maker, lease)

    async with process(maker, do, places=6, ready=lambda: literal(going < 2)):
        await until(lambda: all_done(maker))
    assert most == 2


async def test_a_job_that_is_given_back_goes_on_elsewhere(
    maker: async_sessionmaker, quick: None
) -> None:
    [job_id] = await add(maker)
    started = asyncio.Event()

    async def for_ever(job: Job, lease: Lease) -> None:
        started.set()
        await asyncio.Event().wait()

    async with process(maker, for_ever):
        await asyncio.wait_for(started.wait(), 5)
    job = await read(maker, job_id)
    assert (job.owner, job.attempts, job.status) == (None, 0, "open")

    async with process(maker, lambda _, lease: finish(maker, lease)):
        await until(lambda: all_done(maker))


async def test_a_job_whose_process_died_is_taken_after_a_minute(
    maker: async_sessionmaker, quick: None
) -> None:
    [job_id] = await add(maker, owner=uuid.uuid4(), attempts=1)
    taken: list[int] = []

    async def do(job: Job, lease: Lease) -> None:
        taken.append(job.attempts)
        await finish(maker, lease)

    async with process(maker, do):
        await asyncio.sleep(0.3)
        assert taken == []
        async with maker() as session:
            await session.execute(
                update(Job).values(heartbeat_at=text("now() - interval '61 seconds'"))
            )
            await session.commit()
        await until(lambda: all_done(maker))
    assert taken == [2]
    assert (await read(maker, job_id)).status == "done"


async def test_a_slow_process_cannot_write_about_work_it_lost(
    maker: async_sessionmaker, quick: None
) -> None:
    [job_id] = await add(maker)
    other = uuid.uuid4()
    refused: list[str] = []
    stopped = asyncio.Event()

    async def do(job: Job, lease: Lease) -> None:
        async with maker() as session:
            await session.execute(update(Job).values(owner=other))
            await session.commit()
        for name, write in (("acting", lease.acting()), ("finish", finish(maker, lease))):
            try:
                await write
            except LeaseLost:
                refused.append(name)
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    async with process(maker, do):
        # Renewing finds out by itself, too.
        await asyncio.wait_for(stopped.wait(), 5)
    job = await read(maker, job_id)
    assert refused == ["acting", "finish"]
    assert (job.owner, job.status, job.acted) == (other, "open", False)


async def test_work_stops_when_the_database_is_gone(
    maker: async_sessionmaker, quick: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    await add(maker)
    monkeypatch.setattr(queue, "GIVE_UP_SECONDS", 0.3)
    stopped = asyncio.Event()

    async def gone(*_: object, **__: object) -> bool:
        raise OSError("no database")

    async def do(job: Job, lease: Lease) -> None:
        monkeypatch.setattr(lease, "_set", gone)
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    async with process(maker, do):
        await asyncio.wait_for(stopped.wait(), 5)


async def test_work_that_may_have_changed_something_is_not_repeated(
    maker: async_sessionmaker, quick: None
) -> None:
    [acted] = await add(maker, acted=True, attempts=1)
    [crashing] = await add(maker, attempts=3)
    [fresh] = await add(maker, attempts=2)
    why: dict[uuid.UUID, str | None] = {}

    async def do(job: Job, lease: Lease) -> None:
        why[job.id] = exhausted(job)
        await finish(maker, lease)

    async with process(maker, do):
        await until(lambda: all_done(maker))
    assert "could repeat the change" in (why[acted] or "")
    assert "stopped 3 times" in (why[crashing] or "")
    assert why[fresh] is None


async def test_work_that_fails_is_retried_only_so_often(
    maker: async_sessionmaker, quick: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(queue, "LOST_AFTER", queue.timedelta(0))
    await add(maker)
    tries = 0

    async def do(job: Job, lease: Lease) -> None:
        nonlocal tries
        if exhausted(job):
            await finish(maker, lease)
            return
        tries += 1
        raise RuntimeError("broken")

    async with process(maker, do):
        await until(lambda: all_done(maker))
    assert tries == 3


async def test_a_job_taken_while_the_server_stops_is_given_back(
    maker: async_sessionmaker, quick: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    [job_id] = await add(maker)
    taking = asyncio.Event()
    commit = AsyncSession.commit

    async def slow_commit(session: AsyncSession) -> None:
        await commit(session)
        taking.set()
        await asyncio.sleep(0.1)

    async def for_ever(job: Job, lease: Lease) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(AsyncSession, "commit", slow_commit)
    async with process(maker, for_ever):
        await asyncio.wait_for(taking.wait(), 5)
    job = await read(maker, job_id)
    assert (job.owner, job.attempts) == (None, 0)
