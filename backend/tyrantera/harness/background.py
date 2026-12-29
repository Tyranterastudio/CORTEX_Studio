"""Runs that an application starts and comes back for. They survive a restart of the server.

Why it works this way is in docs/adr/0008-durable-work.md.
"""

import logging
import uuid
from datetime import UTC, datetime
from functools import partial

from sqlalchemy import ColumnElement, Select, and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tyrantera.core.config import Settings
from tyrantera.core.errors import AppError, Conflict, NotFound, TooManyRequests
from tyrantera.core.queue import Lease, LeaseLost, Queue, exhausted
from tyrantera.core.vault import CannotOpen, Sealed, Vault
from tyrantera.harness.access_keys import Caller
from tyrantera.harness.answers import CallOut
from tyrantera.harness.domain.config import load_config
from tyrantera.harness.idempotency import KEPT, Claim
from tyrantera.harness.launch import Input, ready_to_run
from tyrantera.harness.models import (
    AccessKey,
    BackgroundRun,
    Harness,
    HarnessRevision,
    HarnessRun,
)
from tyrantera.harness.releases import ReleaseStage
from tyrantera.harness.runtime.engine import RunState, StageEvent
from tyrantera.harness.runtime.runner import ResultEvent, Runner

logger = logging.getLogger(__name__)


class BackgroundRuns:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        runner: Runner,
        vault: Vault | None,
        settings: Settings,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._runner = runner
        self._vault = vault
        self._settings = settings
        # Keys that rows were encrypted with and that this server does not have.
        self._unreadable: set[str] = set()
        self.queue = Queue(
            sessionmaker,
            BackgroundRun,
            unfinished=BackgroundRun.ended_at.is_(None),
            order=BackgroundRun.created_at.asc(),
            do=self._do,
            places=settings.max_background_runs,
            ready=self._ready,
        )

    # What applications ask for

    async def add(
        self, session: AsyncSession, caller: Caller, given: Input, claim: Claim | None
    ) -> CallOut:
        """Check a run as if it started now, and put it in the queue."""
        if self._vault is None:
            raise Conflict(
                "This server has no key to encrypt with, so it cannot keep a background run. Set "
                "TYR_SECRET_KEY and restart it.",
                code="no_secret_key",
            )
        # Calls that arrive together can pass the limit by a few. It is there to stop a flood.
        waiting = await session.scalar(
            select(func.count())
            .select_from(BackgroundRun)
            .where(
                BackgroundRun.workspace_id == caller.harness.workspace_id,
                BackgroundRun.ended_at.is_(None),
                BackgroundRun.owner.is_(None),
            )
        )
        if (waiting or 0) >= self._settings.max_waiting_runs:
            raise TooManyRequests(
                f"This workspace already has {waiting} background runs waiting. Try again later.",
                code="too_many_waiting",
            )
        stage = ReleaseStage(caller.key.stage)
        checked = await ready_to_run(
            session,
            self._settings,
            self._runner,
            caller.harness,
            given,
            stage=stage,
            access_key_id=caller.key.id,
        )
        row = BackgroundRun(
            id=uuid.uuid4(),
            workspace_id=caller.harness.workspace_id,
            harness_id=caller.harness.id,
            access_key_id=caller.key.id,
            revision=checked.revision,
            stage=stage,
            owner=None,
            heartbeat_at=func.now(),
            created_at=func.now(),
        )
        # As it was given. What policies make of it is worked out again by the server that runs it.
        text = given.model_dump_json(include=set(Input.model_fields))
        sealed = await self._vault.seal(text, _bound(row.id, "input"))
        row.key_id, row.sealed = sealed.key_id, sealed.data
        session.add(row)
        answer = CallOut.unfinished(row)
        if claim is not None and not await claim.keep(session, answer):
            raise Conflict(
                "Another call with this Idempotency-Key has taken over. Ask again for its answer.",
                code="call_in_progress",
            )
        await session.commit()
        self.queue.added()
        return answer

    async def find(
        self, session: AsyncSession, caller: Caller, run_id: uuid.UUID
    ) -> CallOut | None:
        """How it stands. None when it is not here, or its answer is not, so the history counts."""
        row = await session.scalar(_theirs(caller, run_id))
        if row is None:
            return None
        if row.ended_at is None:
            return CallOut.unfinished(row)
        if row.ended_at < datetime.now(UTC) - KEPT:
            return None
        try:
            return CallOut.model_validate_json(await self._open(row, "answer"))
        except CannotOpen:
            return None

    async def cancel(self, session: AsyncSession, caller: Caller, run_id: uuid.UUID) -> None:
        """Stop it if it has not ended. The process that runs it completes the record."""
        row = await session.scalar(_theirs(caller, run_id).with_for_update())
        if row is None:
            ended = await session.scalar(
                select(HarnessRun.id).where(
                    HarnessRun.id == run_id,
                    HarnessRun.harness_id == caller.harness.id,
                    HarnessRun.access_key_id == caller.key.id,
                )
            )
            if ended is None:
                raise NotFound("This access key has no background run with this id.")
            raise Conflict(
                "Only a run that was started with `background` can be stopped this way, within 24 "
                "hours after it ended. This run has ended.",
                code="not_in_background",
            )
        going = row.ended_at is None
        if going:
            await self._end(session, row, RunState.cancelled, "cancelled", "Stopped.")
        await session.commit()
        if going:
            self.queue.cancel(run_id)

    # What the queue does

    def _ready(self) -> ColumnElement[bool]:
        """Leaves out workspaces without a free place, and what only another server can open."""
        return and_(
            BackgroundRun.workspace_id.not_in(self._runner.full()),
            or_(
                BackgroundRun.key_id.not_in(self._unreadable),
                BackgroundRun.created_at < func.now() - KEPT,
            ),
        )

    async def _do(self, work: BackgroundRun, lease: Lease) -> None:
        if work.workspace_id in self._runner.full():
            # Another run took the last place while the database gave out this one.
            await lease.give_back()
            return
        with self._runner.place(work.workspace_id):
            await self._run(work, lease)

    async def _run(self, work: BackgroundRun, lease: Lease) -> None:
        if why := exhausted(work):
            await self._give_up(lease, RunState.failed, "interrupted", why)
            return
        if work.created_at < datetime.now(UTC) - KEPT:
            why = "It waited for 24 hours, so it was not run any more."
            await self._give_up(lease, RunState.failed, "waited_too_long", why)
            return
        if self._vault is None or not self._vault.has_key(work.key_id or ""):
            logger.error("background run is encrypted with a key this server does not have")
            self._unreadable.add(work.key_id or "")
            await lease.give_back()
            return
        try:
            given = Input.model_validate_json(await self._open(work, "input"))
        except CannotOpen:
            why = "What was sent could not be decrypted."
            await self._give_up(lease, RunState.failed, "input_unreadable", why)
            return
        async with self._sessionmaker() as session:
            harness = await session.get(Harness, work.harness_id)
            key = await session.get(AccessKey, work.access_key_id)
            if harness is None or key is None:
                # Deleted, and this run with it.
                raise LeaseLost
            if key.revoked_at is not None:
                why = "Its access key was revoked before it ran."
                await self._give_up(lease, RunState.cancelled, "access_key_revoked", why)
                return
            try:
                request = await ready_to_run(
                    session,
                    self._settings,
                    self._runner,
                    harness,
                    given,
                    stage=ReleaseStage(work.stage),
                    revision=work.revision,
                    access_key_id=key.id,
                )
            except AppError as refused:
                await self._give_up(lease, RunState.failed, refused.code, refused.message)
                return
            began = await session.scalar(
                update(BackgroundRun)
                .where(lease.mine)
                .values(started_at=func.coalesce(BackgroundRun.started_at, func.now()))
                .returning(BackgroundRun.id)
            )
            await session.commit()
        if began is None:
            raise LeaseLost
        await self._runner.run(
            request, run_id=work.id, settle=partial(self._settle, work), acting=lease.acting
        )

    async def _settle(
        self, work: BackgroundRun, session: AsyncSession, result: ResultEvent
    ) -> None:
        """End the work with this result, in the transaction that records the run."""
        row = await session.scalar(
            select(BackgroundRun)
            .where(BackgroundRun.id == work.id, BackgroundRun.owner == work.owner)
            .with_for_update()
        )
        # A run that was stopped while the work has not ended was stopped by its server, which gives
        # it back. One that got to its end although the application stopped it stays stopped.
        stopped = result.run.status == RunState.cancelled
        if row is None or (row.ended_at is None) == stopped:
            raise LeaseLost
        await self._keep(row, CallOut.ended(result))

    async def _give_up(self, lease: Lease, status: RunState, code: str, message: str) -> None:
        async with self._sessionmaker() as session:
            row = await session.scalar(select(BackgroundRun).where(lease.mine).with_for_update())
            if row is None:
                raise LeaseLost
            await self._end(session, row, status, code, message)
            await session.commit()

    async def _end(
        self, session: AsyncSession, row: BackgroundRun, status: RunState, code: str, message: str
    ) -> None:
        """End it without a result, and record that. What is not known is left empty."""
        now = datetime.now(UTC)
        started = row.started_at or now
        took = max(0, round((now - started).total_seconds() * 1000))
        step = StageEvent(at_ms=took, state=status, detail=message)
        run = HarnessRun(
            id=row.id,
            workspace_id=row.workspace_id,
            harness_id=row.harness_id,
            access_key_id=row.access_key_id,
            revision=row.revision,
            stage=row.stage,
            status=status,
            model_calls=0 if row.started_at is None else None,
            duration_ms=took,
            cut_off=False,
            error_code=code,
            error_message=message,
            steps=[step.model_dump(mode="json")],
            started_at=started,
        )
        session.add(run)
        config = await session.scalar(
            select(HarnessRevision.config).where(
                HarnessRevision.harness_id == row.harness_id, HarnessRevision.number == row.revision
            )
        )
        said = load_config(config or {}).reliability.failure_message
        await self._keep(row, CallOut.build(run, None, said))

    async def _keep(self, row: BackgroundRun, answer: CallOut) -> None:
        """Put the answer in the place of the input."""
        row.key_id = row.sealed = None
        if self._vault is not None:
            sealed = await self._vault.seal(answer.model_dump_json(), _bound(row.id, "answer"))
            row.key_id, row.sealed = sealed.key_id, sealed.data
        row.ended_at = row.ended_at or datetime.now(UTC)

    async def _open(self, row: BackgroundRun, what: str) -> str:
        if self._vault is None or row.key_id is None or row.sealed is None:
            raise CannotOpen
        return await self._vault.open(Sealed(row.key_id, row.sealed), _bound(row.id, what))


def _theirs(caller: Caller, run_id: uuid.UUID) -> Select[BackgroundRun]:
    return select(BackgroundRun).where(
        BackgroundRun.id == run_id,
        BackgroundRun.harness_id == caller.harness.id,
        BackgroundRun.access_key_id == caller.key.id,
    )


def _bound(run_id: uuid.UUID, what: str) -> bytes:
    """Ties a text to its row, and an answer can never pass for an input."""
    return run_id.bytes + what.encode()
