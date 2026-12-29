"""Where reviewers see and answer what a policy escalated."""

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from tyrantera.audit import service as audit
from tyrantera.core.db import SessionDep
from tyrantera.core.errors import NotFound
from tyrantera.harness import reviews
from tyrantera.harness.domain.config import GuardrailStage
from tyrantera.harness.models import AccessKey, Harness
from tyrantera.harness.reviews import Review, Reviews
from tyrantera.harness.run_api import ApprovalIn
from tyrantera.identity.access import Access, Permission, require_somewhere, roles_in
from tyrantera.identity.models import User

router = APIRouter(prefix="/v1/workspaces/{workspace_id}/reviews", tags=["reviews"])

CanReview = Annotated[Access, Depends(require_somewhere(Permission.run_review))]


class ReviewOut(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID
    harness_id: uuid.UUID
    harness_name: str
    revision: int
    release_stage: str | None
    started_by: str = Field(description="A person's name, or the access key an application used.")
    by_application: bool
    policy: str
    policy_stage: GuardrailStage
    detail: str
    seconds_left: int = Field(description="The run stops when nobody answers by then.")


class ReviewContent(BaseModel):
    """What it is about, which is stored nowhere."""

    text: str
    reason: str = Field(description="Why the model that judged decided this. Empty if none did.")


def _reviews(request: Request) -> Reviews:
    found: Reviews = request.app.state.runner.reviews
    return found


@router.get("")
async def list_reviews(access: CanReview, session: SessionDep, request: Request) -> list[ReviewOut]:
    """Runs waiting for a reviewer, oldest first. Leaves out runs that you started yourself."""
    waiting = _reviews(request).waiting(access.user.id, await roles_in(session, access))
    if not waiting:
        return []
    harnesses = await _names(session, Harness, {r.harness_id for r in waiting})
    users = await _names(session, User, {r.user_id for r in waiting})
    keys = await _names(session, AccessKey, {r.access_key_id for r in waiting})
    now = datetime.now(UTC)

    def out(review: Review) -> ReviewOut:
        about = review.about
        by_application = review.user_id is None
        names, who = (keys, review.access_key_id) if by_application else (users, review.user_id)
        left = reviews.REVIEW_SECONDS - (now - review.asked_at).total_seconds()
        return ReviewOut(
            id=about.approval_id,
            run_id=review.run_id,
            harness_id=review.harness_id,
            harness_name=harnesses.get(review.harness_id, ""),
            revision=review.revision,
            release_stage=review.stage,
            started_by=names.get(who, ""),
            by_application=by_application,
            policy=about.policy,
            policy_stage=about.stage,
            detail=about.detail,
            seconds_left=max(0, round(left)),
        )

    return [out(r) for r in waiting]


async def _names(
    session: SessionDep, table: type[Harness | User | AccessKey], ids: set[uuid.UUID | None]
) -> dict[uuid.UUID | None, str]:
    rows = await session.execute(select(table.id, table.name).where(table.id.in_(ids - {None})))
    return {row.id: row.name for row in rows}


@router.get("/{review_id}")
async def get_review_content(
    review_id: uuid.UUID, access: CanReview, session: SessionDep, request: Request
) -> ReviewContent:
    roles = await roles_in(session, access)
    about = _reviews(request).find(access.user.id, roles, review_id).about
    return ReviewContent(text=about.text, reason=about.reason)


@router.post("/{review_id}", status_code=204)
async def answer_review(
    review_id: uuid.UUID,
    body: ApprovalIn,
    access: CanReview,
    session: SessionDep,
    request: Request,
) -> None:
    """Let the run go on, or stop it. The first answer counts, and the audit log keeps it."""
    roles = await roles_in(session, access)
    review = _reviews(request).take(access.user.id, roles, review_id)
    try:
        harness = await session.get_one(Harness, review.harness_id)
        audit.record(
            session,
            workspace_id=access.workspace.id,
            actor_id=access.user.id,
            action="review.approved" if body.approved else "review.declined",
            target_type="harness",
            target_id=harness.id,
            target_label=harness.name,
            policy=review.about.policy,
            run=str(review.run_id),
        )
        await session.commit()
    except BaseException:
        # What cannot be recorded is not let through.
        if not review.answer.done():
            review.answer.set_result(False)
        raise
    if review.answer.done():
        raise NotFound("The run ended before your answer reached it.")
    review.answer.set_result(body.approved)
