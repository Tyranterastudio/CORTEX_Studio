"""What applications call, with an access key instead of a signed-in person."""

import json
import uuid
from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Annotated, Any, Literal, Self

from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from tyrantera.core.config import SettingsDep
from tyrantera.core.db import SessionDep
from tyrantera.core.errors import AppError, NotFound
from tyrantera.harness import service
from tyrantera.harness.access_keys import Caller, Reading, Starting
from tyrantera.harness.answers import CallOut
from tyrantera.harness.background import BackgroundRuns
from tyrantera.harness.domain.config import load_config
from tyrantera.harness.idempotency import Claim, claim
from tyrantera.harness.launch import STREAM_HEADERS, Input, launch, lines
from tyrantera.harness.models import HarnessRun
from tyrantera.harness.releases import ReleaseStage
from tyrantera.harness.runtime.engine import ApprovalEvent, DeltaEvent, ResetEvent, RunState
from tyrantera.harness.runtime.runner import ResultEvent, RunEvent, StartedEvent

router = APIRouter(prefix="/v1/harnesses", tags=["for applications"])


class CallIn(Input):
    stream: bool = Field(
        default=False, description="Answer with one JSON event per line while the run goes on."
    )
    background: bool = Field(
        default=False,
        description="Answer at once with the id of the run, and look it up later. Not with "
        "`stream`.",
    )

    @model_validator(mode="after")
    def _one_way(self) -> Self:
        if self.stream and self.background:
            raise ValueError("a run in the background has nobody to stream to")
        return self


class CallResultEvent(BaseModel):
    """Always the last event. Only this holds an accepted response."""

    type: Literal["result"] = "result"
    run: CallOut


class WaitingEvent(BaseModel):
    """A reviewer has to decide before the run goes on, which can take minutes."""

    type: Literal["waiting"] = "waiting"


CallEvent = StartedEvent | WaitingEvent | DeltaEvent | ResetEvent | CallResultEvent


@router.post(
    "/{harness_id}/runs",
    response_model=CallOut,
    responses={
        200: {
            "description": "How the run ended. A run that failed is also a 200, so read `status`.",
            "content": {"application/x-ndjson": {}},
            "headers": {
                "Idempotency-Replayed": {
                    "description": "`true` when this is the answer that an earlier call got.",
                    "schema": {"type": "string"},
                }
            },
        },
        202: {
            "model": CallOut,
            "description": "With `background`: the run is `queued`. A repeat with the same "
            "`Idempotency-Key` gets the same run, as it is by then.",
        },
    },
)
async def call_harness(
    harness_id: uuid.UUID,
    body: CallIn,
    caller: Starting,
    session: SessionDep,
    settings: SettingsDep,
    request: Request,
    idempotency_key: Annotated[
        str | None,
        Header(
            alias="Idempotency-Key",
            min_length=1,
            max_length=255,
            pattern="^[!-~]+$",
            description="Your own name for this call, new for each one, such as a UUID. Send the "
            "same one to repeat the call without running it twice.",
        ),
    ] = None,
) -> CallOut | JSONResponse | StreamingResponse:
    """Run whatever is in the stage of the access key. Closing the connection stops the run.

    Nobody is there to approve anything, so what needs approval is declined. What a policy escalates
    waits up to 10 minutes for a reviewer, so allow for that in your timeout.

    With `stream`, each line is an event: `started`, `delta` with provisional text, `reset` when
    that text is to be thrown away, `waiting` when a reviewer has to decide, and last `result`. Its
    `run` is what you get without `stream`.

    With an `Idempotency-Key`, a repeat of the call within 24 hours gets the answer of the first and
    the header `Idempotency-Replayed: true`. With `stream` that is only `started` and `result`.
    While the first is still going, a repeat gets 409 `call_in_progress`. One with another body gets
    422 `idempotency_key_reused`. The answer is stored for that time, encrypted. Closing the
    connection does not stop such a run, so you can come back for its answer. If the call was
    refused, or the server stopped before the run ended, a repeat runs.

    With `background`, the answer is a 202 as soon as the run is in the queue, and has its `id`.
    Everything that can refuse a call is checked before that. The run is of the revision that was in
    the stage then. It goes on when the server restarts, and may then start again, unless a tool
    that can change something was called: then it ends as `failed` with `interrupted`. Look it up
    with its id, or stop it with `/cancel`. What was sent is stored, encrypted, until the run has
    ended, and the answer for 24 hours after that.
    """
    held: Claim | None = None
    if idempotency_key is not None:
        state = request.app.state
        found = await claim(
            session,
            state.sessionmaker,
            state.vault,
            caller,
            idempotency_key,
            body,
            CallOut.ended,
        )
        if not isinstance(found, Claim):
            if body.background:
                return await _started(found, caller, session, request)
            return _replayed(found, stream=body.stream)
        held = found
    try:
        if body.background:
            runs: BackgroundRuns = request.app.state.background_runs
            queued = await runs.add(session, caller, body, held)
            return JSONResponse(queued.model_dump(mode="json"), status_code=202)
        events = await launch(
            session,
            settings,
            request,
            caller.harness,
            body,
            stage=ReleaseStage(caller.key.stage),
            access_key_id=caller.key.id,
            claim=held,
        )
    except BaseException:
        if held is not None:
            await held.release()
        raise
    if body.stream:
        return StreamingResponse(
            lines(_public(events)), media_type="application/x-ndjson", headers=STREAM_HEADERS
        )
    async with aclosing(events):
        async for event in events:
            if isinstance(event, ResultEvent):
                return CallOut.ended(event)
    if await request.is_disconnected():
        raise CallerLeft("The connection was closed.")
    raise RunLost("The run ended without a result.")


@router.get("/{harness_id}/runs/{run_id}")
async def look_up_run(
    run_id: uuid.UUID, caller: Reading, session: SessionDep, request: Request
) -> CallOut:
    """How a run ended that this same access key started. Any other run is a 404.

    A background run is found from the start: it is `queued`, then `running`, and has its `output`
    for 24 hours after it ended. Any other is a 404 while it is still going.

    A run older than the harness keeps its runs is a 404 too. Otherwise `output` is null unless
    the harness stores content, which is off by default: then `status` still says how it ended.

    Looking up runs has a pace of its own, 60 a minute or that of the key if it is higher. It takes
    nothing from the runs the key may start.
    """
    return await _look_up(run_id, caller, session, request)


@router.post("/{harness_id}/runs/{run_id}/cancel")
async def cancel_run(
    run_id: uuid.UUID, caller: Reading, session: SessionDep, request: Request
) -> CallOut:
    """Stop a background run that this access key started, whether it waits or goes on.

    The answer is the run as it is then. One that had ended stays as it was, so asking twice is
    fine, and `status` says which it is. What its tools have done is not undone. Any other run that
    this key started and that has ended is a 409 `not_in_background`. It counts as looking up a run.
    """
    runs: BackgroundRuns = request.app.state.background_runs
    await runs.cancel(session, caller, run_id)
    return await _look_up(run_id, caller, session, request)


async def _look_up(
    run_id: uuid.UUID, caller: Caller, session: AsyncSession, request: Request
) -> CallOut:
    runs: BackgroundRuns = request.app.state.background_runs
    if found := await runs.find(session, caller, run_id):
        return found
    run = await session.scalar(
        select(HarnessRun)
        .where(
            HarnessRun.id == run_id,
            HarnessRun.harness_id == caller.harness.id,
            HarnessRun.access_key_id == caller.key.id,
        )
        .options(undefer(HarnessRun.content))
    )
    if run is None:
        raise NotFound("This access key has no finished run with this id.")
    failure_message = ""
    if run.status != RunState.completed:
        revision = await service.get_revision(session, caller.harness, run.revision)
        failure_message = load_config(revision.config).reliability.failure_message
    return CallOut.build(run, (run.content or {}).get("output"), failure_message)


async def _started(
    first: dict[str, Any], caller: Caller, session: AsyncSession, request: Request
) -> JSONResponse:
    """The background run that an earlier call started, as it is now."""
    try:
        now = await _look_up(uuid.UUID(first["id"]), caller, session, request)
        first = now.model_dump(mode="json")
    except NotFound:
        # Its record was deleted early. What the first call was told is still true.
        pass
    return JSONResponse(first, status_code=202, headers={"Idempotency-Replayed": "true"})


def _replayed(run: dict[str, Any], *, stream: bool) -> JSONResponse | StreamingResponse:
    """What was stored, as it was, even if a newer version of the server would add to it."""
    headers = {"Idempotency-Replayed": "true"}
    if not stream:
        return JSONResponse(run, headers=headers)
    events = ({"type": "started", "run_id": run["id"]}, {"type": "result", "run": run})
    return StreamingResponse(
        (json.dumps(event) + "\n" for event in events),
        media_type="application/x-ndjson",
        headers=STREAM_HEADERS | headers,
    )


class CallerLeft(AppError):
    """Nobody gets this answer. It keeps the log from counting a failure of the server."""

    status = 499
    code = "caller_left"


class RunLost(AppError):
    status = 500
    code = "internal_error"


async def _public(events: AsyncGenerator[RunEvent]) -> AsyncGenerator[CallEvent]:
    """Leaves out how the answer came about, such as what tools were sent and answered."""
    async with aclosing(events):
        async for event in events:
            if isinstance(event, ResultEvent):
                yield CallResultEvent(run=CallOut.ended(event))
            elif isinstance(event, ApprovalEvent) and event.escalated:
                yield WaitingEvent()
            elif isinstance(event, StartedEvent | ResetEvent) or (
                isinstance(event, DeltaEvent) and not event.thinking
            ):
                yield event
