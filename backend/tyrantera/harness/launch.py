"""Starting a run of a saved revision, whoever asks for it."""

import asyncio
import uuid
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing
from typing import Annotated

from fastapi import Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from tyrantera.core.config import Settings
from tyrantera.core.errors import Conflict, Invalid
from tyrantera.harness import service
from tyrantera.harness.credentials import require_credentials
from tyrantera.harness.domain.config import JsonObject, load_config
from tyrantera.harness.domain.validation import Severity, validate
from tyrantera.harness.models import Harness
from tyrantera.harness.releases import ReleaseStage, revision_in
from tyrantera.harness.runtime.guardrails import screen
from tyrantera.harness.runtime.prepare import Turn, candidates, prepare, run_blockers
from tyrantera.harness.runtime.recorded import record_request
from tyrantera.harness.runtime.runner import Claim, RunEvent, Runner, RunRequest

STREAM_HEADERS = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}


class Input(BaseModel):
    values: Annotated[JsonObject, Field(max_length=200)] = Field(
        default={}, description="Variables, and `user_message`."
    )
    history: Annotated[list[Turn], Field(max_length=500)] = Field(
        default=[], description="Earlier turns, oldest first."
    )


async def ready_to_run(
    session: AsyncSession,
    settings: Settings,
    runner: Runner,
    harness: Harness,
    given: Input,
    *,
    stage: ReleaseStage | None = None,
    revision: int | None = None,
    model: str | None = None,
    user_id: uuid.UUID | None = None,
    access_key_id: uuid.UUID | None = None,
    claim: Claim | None = None,
) -> RunRequest:
    """Everything that is checked before a run, or `AppError` when it cannot start.

    It is for the revision, or else what is in the stage, or else the latest one. `model` is the id
    of the one model of it to use, instead of the one it would choose. Whoever calls has checked
    that the caller may.
    """
    if harness.archived_at is not None:
        raise Conflict("This harness is archived. Restore it to run it.", code="archived")
    number = revision or harness.head_revision
    if stage is not None and revision is None:
        number = await revision_in(session, harness, stage)
    row = await service.get_revision(session, harness, number)
    config = load_config(row.config)
    if model is not None and all(b.id != model for b in config.models.bindings):
        raise Invalid(f"Revision {number} has no model called “{model}”.", code="model_unknown")
    errors = [i for i in validate(config) if i.severity == Severity.error]
    if blocked := errors or run_blockers(config, only=model):
        raise Invalid(blocked[0].message, code="not_runnable", details=blocked)

    await require_credentials(session, harness.workspace_id, config, settings, only=model)

    screened = await asyncio.to_thread(screen, config, given.values, given.history)
    prepared = prepare(config, screened.values, screened.history)
    bindings, reason = candidates(
        config,
        screened.values,
        prepared.estimated_tokens,
        only=model,
        paces=runner.speeds.paces(harness.workspace_id, config),
    )
    # Model calls are slow, so the database connection goes back before the first one.
    await session.close()
    return RunRequest(
        workspace_id=harness.workspace_id,
        harness_id=harness.id,
        user_id=user_id,
        access_key_id=access_key_id,
        claim=claim,
        revision=number,
        stage=stage,
        config=config,
        prepared=prepared,
        candidates=bindings,
        reason=reason,
        decisions=screened.decisions,
        recorded=record_request(
            config,
            given.values,
            given.history,
            screened.values,
            screened.history,
            model=model,
        ),
    )


async def launch(
    session: AsyncSession,
    settings: Settings,
    request: Request,
    harness: Harness,
    given: Input,
    *,
    stage: ReleaseStage | None = None,
    revision: int | None = None,
    model: str | None = None,
    user_id: uuid.UUID | None = None,
    access_key_id: uuid.UUID | None = None,
    claim: Claim | None = None,
) -> AsyncGenerator[RunEvent]:
    """Start a run. It stops when the request is closed, unless there is a claim, which keeps the
    answer for a repeat of the call."""
    runner: Runner = request.app.state.runner
    checked = await ready_to_run(
        session,
        settings,
        runner,
        harness,
        given,
        stage=stage,
        revision=revision,
        model=model,
        user_id=user_id,
        access_key_id=access_key_id,
        claim=claim,
    )
    return runner.start(checked, request.is_disconnected)


async def lines[T: BaseModel](events: AsyncGenerator[T]) -> AsyncIterator[str]:
    async with aclosing(events):
        async for event in events:
            yield event.model_dump_json() + "\n"
