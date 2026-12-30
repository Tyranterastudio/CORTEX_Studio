"""Runs that a policy handed to a reviewer: someone who may review the harness, but not
who started them."""

import asyncio
import logging
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tyrantera.core.errors import NotFound
from tyrantera.harness.runtime.engine import ApprovalEvent, Verdict
from tyrantera.identity.access import Permission, harness_roles, may
from tyrantera.identity.models import Role

logger = logging.getLogger(__name__)

REVIEW_SECONDS = 600
_REVIEWERS = {role for role in Role if may(role, Permission.run_review)}


@dataclass(frozen=True)
class Review:
    """A waiting run. What it is about is kept in memory only, and gone once it is answered."""

    about: ApprovalEvent
    run_id: uuid.UUID
    workspace_id: uuid.UUID
    harness_id: uuid.UUID
    revision: int
    stage: str | None
    user_id: uuid.UUID | None
    access_key_id: uuid.UUID | None
    asked_at: datetime
    answer: asyncio.Future[bool] = field(
        default_factory=lambda: asyncio.get_running_loop().create_future()
    )


# Tells reviewers elsewhere, and gets a way to ask whether the review is still open. Must not wait.
Announce = Callable[[Review, Callable[[], bool]], None]


class Reviews:
    def __init__(
        self, sessionmaker: async_sessionmaker[AsyncSession], announce: Announce | None = None
    ) -> None:
        self._sessionmaker = sessionmaker
        self._announce = announce
        self._open: dict[uuid.UUID, Review] = {}

    async def ask(self, review: Review) -> Verdict:
        """Wait for a reviewer. Says so at once when there is nobody else to ask."""
        if not await self._has_reviewer(review):
            return "nobody"
        key = review.about.approval_id
        self._open[key] = review
        logger.info("run waits for a reviewer")
        try:
            if self._announce is not None:
                try:
                    self._announce(review, lambda: key in self._open)
                except Exception:
                    logger.exception("review could not be announced")
            await asyncio.wait({review.answer}, timeout=REVIEW_SECONDS)
            if not review.answer.done() and key in self._open:
                return "unanswered"
            # Once taken, the answer always follows, after it is in the audit log.
            return "approved" if await review.answer else "declined"
        finally:
            self._open.pop(key, None)
            review.answer.cancel()

    def waiting(self, user_id: uuid.UUID, roles: Mapping[uuid.UUID, Role]) -> list[Review]:
        """What this person can answer, oldest first. Their own runs are for someone else.

        `roles` are those that they have, by harness.
        """
        return [
            r
            for r in self._open.values()
            if roles.get(r.harness_id) in _REVIEWERS and r.user_id != user_id
        ]

    def find(self, user_id: uuid.UUID, roles: Mapping[uuid.UUID, Role], key: uuid.UUID) -> Review:
        for review in self.waiting(user_id, roles):
            if review.about.approval_id == key:
                return review
        raise NotFound("This is no longer waiting for a reviewer.")

    def take(self, user_id: uuid.UUID, roles: Mapping[uuid.UUID, Role], key: uuid.UUID) -> Review:
        """Claim a review, so nobody else can answer it. Whoever takes it has to settle `answer`."""
        review = self.find(user_id, roles, key)
        del self._open[key]
        return review

    async def _has_reviewer(self, review: Review) -> bool:
        people = harness_roles().subquery()
        query = select(people.c.user_id).where(
            people.c.harness_id == review.harness_id, people.c.role.in_(_REVIEWERS)
        )
        if review.user_id is not None:
            query = query.where(people.c.user_id != review.user_id)
        async with self._sessionmaker() as session:
            return (await session.scalar(query.limit(1))) is not None
