"""Tells reviewers outside the Studio that a run waits, at the address their workspace stored.

It works beside the run: nothing here can delay a review or change how it ends.
"""

import asyncio
import json
import logging
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import undefer

from tyrantera.core.vault import CannotOpen, Sealed, Vault
from tyrantera.harness import reviews
from tyrantera.harness.models import Harness, ReviewWebhook
from tyrantera.harness.reviews import Review
from tyrantera.harness.runtime.webhook import (
    Notice,
    Target,
    WebhookError,
    WebhookKind,
    WebhookSender,
    message,
)

logger = logging.getLogger(__name__)

MAX_SENDING = 8
MAX_WAITING = 500
MAX_WAITING_PER_WORKSPACE = 20
# How long to wait before the second and the third attempt.
RETRY_SECONDS = (2.0, 10.0)
_DELIVERED = "It was delivered."
_LEFT_OUT = "Some notices were left out, because too many were waiting."


def _bound_to(row: ReviewWebhook) -> bytes:
    """What the address only opens with, so it cannot be moved to another row or service."""
    return json.dumps([str(row.workspace_id), str(row.id), row.kind, row.host]).encode()


async def seal(vault: Vault, row: ReviewWebhook, target: Target) -> None:
    text = json.dumps([target.url, target.secret])
    sealed = await vault.seal(text, _bound_to(row))
    row.key_id, row.sealed = sealed.key_id, sealed.data


async def _open(vault: Vault, row: ReviewWebhook) -> Target:
    url, secret = json.loads(await vault.open(Sealed(row.key_id, row.sealed), _bound_to(row)))
    return Target(WebhookKind(row.kind), url, secret)


async def reseal(vault: Vault, row: ReviewWebhook) -> None:
    """Encrypt again with the current key."""
    await seal(vault, row, await _open(vault, row))


@dataclass(frozen=True)
class Sent:
    ok: bool
    detail: str
    at: datetime


class ReviewWebhooks:
    """Sends in the background. One notice at a time for a workspace, so none holds up the rest."""

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        sender: WebhookSender,
        vault: Vault | None,
        studio_url: str,
    ) -> None:
        self._sessionmaker = sessionmaker
        self.sender = sender
        self._vault = vault
        self._studio_url = studio_url
        self._tasks: set[asyncio.Task[None]] = set()
        self._waiting: Counter[uuid.UUID] = Counter()
        self._lanes: dict[uuid.UUID, asyncio.Lock] = {}
        self._left_out: set[uuid.UUID] = set()
        self._sending = asyncio.Semaphore(MAX_SENDING)

    def link(self, workspace_id: uuid.UUID) -> str:
        return f"{self._studio_url}/w/{workspace_id}/reviews"

    def announce(self, review: Review, is_open: Callable[[], bool]) -> None:
        """Send one notice, unless the review ends first. Returns at once."""
        workspace_id = review.workspace_id
        if self._waiting[workspace_id] >= MAX_WAITING_PER_WORKSPACE:
            self._left_out.add(workspace_id)
        elif len(self._tasks) < MAX_WAITING:
            self._waiting[workspace_id] += 1
            lane = self._lanes.setdefault(workspace_id, asyncio.Lock())
            task = asyncio.create_task(self._deliver(review, is_open, lane))
            self._tasks.add(task)
            task.add_done_callback(lambda done: self._finished(done, workspace_id))
            return
        logger.warning("review notice left out", extra={"workspace_id": workspace_id})

    def _finished(self, task: asyncio.Task[None], workspace_id: uuid.UUID) -> None:
        self._tasks.discard(task)
        self._waiting[workspace_id] -= 1
        if not self._waiting[workspace_id]:
            del self._waiting[workspace_id], self._lanes[workspace_id]
        if not task.cancelled() and (error := task.exception()):
            logger.error("review notice failed unexpectedly", exc_info=error)

    async def test(self, workspace_id: uuid.UUID) -> Sent | None:
        """Send a test message once, and say what came of it. None when nothing is stored."""
        async with self._sending:
            row = await self._load(workspace_id)
            if row is None:
                return None
            try:
                await self._send(row, str(uuid.uuid4()), None)
                ok, detail = True, _DELIVERED
            except WebhookError as error:
                ok, detail = False, error.message
        return await self._record(row.id, ok, detail)

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    async def _deliver(
        self, review: Review, is_open: Callable[[], bool], lane: asyncio.Lock
    ) -> None:
        async with lane:
            for pause in (*RETRY_SECONDS, 0):
                async with self._sending:
                    failed = await self._attempt(review, is_open)
                if failed is None or not failed.retryable or not pause:
                    return
                await asyncio.sleep(max(pause, failed.wait))

    async def _attempt(self, review: Review, is_open: Callable[[], bool]) -> WebhookError | None:
        """Try once and record what came of it. Returns a failure, and None when all is done."""
        if not is_open():
            return None
        # Read for each attempt, so an address that was replaced or removed gets nothing more.
        row = await self._load(review.workspace_id)
        if row is None:
            return None
        failed = None
        try:
            if not await self._send(row, *await self._notice(review), is_open):
                return None
        except WebhookError as error:
            failed = error
        ok, detail = failed is None, failed.message if failed else _DELIVERED
        # With the last one of a crowd, or a later one would hide it at once.
        if review.workspace_id in self._left_out and self._waiting[review.workspace_id] == 1:
            self._left_out.discard(review.workspace_id)
            ok, detail = False, _LEFT_OUT
        await self._record(row.id, ok, detail)
        return failed

    async def _load(self, workspace_id: uuid.UUID) -> ReviewWebhook | None:
        async with self._sessionmaker() as session:
            found: ReviewWebhook | None = await session.scalar(
                select(ReviewWebhook)
                .where(ReviewWebhook.workspace_id == workspace_id)
                .options(undefer(ReviewWebhook.sealed))
            )
            return found

    async def _notice(self, review: Review) -> tuple[str, Notice]:
        async with self._sessionmaker() as session:
            name = await session.scalar(select(Harness.name).where(Harness.id == review.harness_id))
        about = review.about
        return str(about.approval_id), Notice(
            review_id=about.approval_id,
            harness=name or "",
            policy=about.policy,
            stage=about.stage,
            by_application=review.user_id is None,
            expires_at=review.asked_at + timedelta(seconds=reviews.REVIEW_SECONDS),
        )

    async def _send(
        self,
        row: ReviewWebhook,
        message_id: str,
        notice: Notice | None,
        still_wanted: Callable[[], bool] = lambda: True,
    ) -> bool:
        try:
            if self._vault is None:
                raise CannotOpen
            target = await _open(self._vault, row)
        except CannotOpen:
            raise WebhookError("The stored address cannot be read. Enter it again.") from None
        body = message(target.kind, notice, self.link(row.workspace_id))
        return await self.sender.send(target, message_id, body, still_wanted)

    async def _record(self, webhook_id: uuid.UUID, ok: bool, detail: str) -> Sent:
        """Keep the last result for Settings. Not for an address that is gone by now."""
        sent = Sent(ok, detail, datetime.now(UTC))
        if not ok:
            logger.warning("review webhook failed", extra={"error": detail})
        async with self._sessionmaker() as session:
            await session.execute(
                update(ReviewWebhook)
                .where(ReviewWebhook.id == webhook_id)
                .values(last_at=sent.at, last_ok=ok, last_detail=detail)
            )
            await session.commit()
        return sent
