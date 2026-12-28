"""What applications call, with an access key instead of a signed-in person."""

import uuid
from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Literal, Self

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from tyrantera.core.config import SettingsDep
from tyrantera.core.db import SessionDep
from tyrantera.core.errors import AppError
from tyrantera.harness.access_keys import CalledWith
from tyrantera.harness.launch import STREAM_HEADERS, Input, launch, lines
from tyrantera.harness.releases import ReleaseStage
from tyrantera.harness.runtime.engine import ApprovalEvent, DeltaEvent, ResetEvent, RunState
from tyrantera.harness.runtime.runner import ResultEvent, RunEvent, StartedEvent

router = APIRouter(prefix="/v1/harnesses", tags=["for applications"])


class CallIn(Input):
    stream: bool = Field(
        default=False, description="Answer with one JSON event per line while the run goes on."
    )


class CallError(BaseModel):
    code: str
    message: str = Field(description="For you, not for your users.")


class CallOut(BaseModel):
    id: uuid.UUID
    status: RunState = Field(description="Only `completed` has an output.")
    revision: int
    stage: ReleaseStage
    output: str | None = Field(
        description="The accepted response. With a JSON output contract, it is that JSON as text."
    )
    failure_message: str = Field(
        description="What the harness says to its user on failure. Empty when completed."
    )
    error: CallError | None
    cut_off: bool = Field(description="The model reached the output limit.")
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: float | None = Field(description="An estimate from list prices, if known.")
    duration_ms: int

    @classmethod
    def build(cls, event: ResultEvent) -> Self:
        run = event.run
        failed = run.error_code is not None
        return cls(
            id=run.id,
            status=run.status,
            revision=run.revision,
            stage=ReleaseStage(run.stage or ""),
            output=event.output,
            failure_message=event.failure_message,
            error=CallError(code=run.error_code or "", message=run.error_message or "")
            if failed
            else None,
            cut_off=run.cut_off,
            input_tokens=run.input_tokens,
            output_tokens=run.output_tokens,
            cost_usd=run.cost_usd,
            duration_ms=run.duration_ms,
        )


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
        }
    },
)
async def call_harness(
    harness_id: uuid.UUID,
    body: CallIn,
    called: CalledWith,
    session: SessionDep,
    settings: SettingsDep,
    request: Request,
) -> CallOut | StreamingResponse:
    """Run whatever is in the stage of the access key. Closing the connection stops the run.

    Nobody is there to approve anything, so what needs approval is declined. What a policy escalates
    waits up to 10 minutes for a reviewer, so allow for that in your timeout.

    With `stream`, each line is an event: `started`, `delta` with provisional text, `reset` when
    that text is to be thrown away, `waiting` when a reviewer has to decide, and last `result`. Its
    `run` is what you get without `stream`.
    """
    key, harness = called
    events = await launch(
        session,
        settings,
        request,
        harness,
        body,
        stage=ReleaseStage(key.stage),
        access_key_id=key.id,
    )
    if body.stream:
        return StreamingResponse(
            lines(_public(events)), media_type="application/x-ndjson", headers=STREAM_HEADERS
        )
    async with aclosing(events):
        async for event in events:
            if isinstance(event, ResultEvent):
                return CallOut.build(event)
    if await request.is_disconnected():
        raise CallerLeft("The connection was closed, so the run was stopped.")
    raise RunLost("The run ended without a result.")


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
                yield CallResultEvent(run=CallOut.build(event))
            elif isinstance(event, ApprovalEvent) and event.escalated:
                yield WaitingEvent()
            elif isinstance(event, StartedEvent | ResetEvent) or (
                isinstance(event, DeltaEvent) and not event.thinking
            ):
                yield event
