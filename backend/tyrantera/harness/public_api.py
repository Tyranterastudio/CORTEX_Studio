"""What applications call, with an access key instead of a signed-in person."""

import json
import uuid
from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Annotated, Any, Literal, Self

from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import undefer

from tyrantera.core.config import SettingsDep
from tyrantera.core.db import SessionDep
from tyrantera.core.errors import AppError, NotFound
from tyrantera.harness import service
from tyrantera.harness.access_keys import Reading, Starting
from tyrantera.harness.domain.config import load_config
from tyrantera.harness.idempotency import Claim, claim
from tyrantera.harness.launch import STREAM_HEADERS, Input, launch, lines
from tyrantera.harness.models import HarnessRun
from tyrantera.harness.releases import ReleaseStage
from tyrantera.harness.runtime.engine import ApprovalEvent, DeltaEvent, ResetEvent, RunState
from tyrantera.harness.runtime.runner import ResultEvent, RunEvent, RunOut, StartedEvent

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
        description="The accepted response. With a JSON output contract, it is that JSON as text. "
        "When you look up a run, null unless the harness stores content."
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
    def build(cls, run: RunOut | HarnessRun, output: str | None, failure_message: str) -> Self:
        failed = run.error_code is not None
        return cls(
            id=run.id,
            status=RunState(run.status),
            revision=run.revision,
            stage=ReleaseStage(run.stage or ""),
            output=output,
            failure_message=failure_message,
            error=CallError(code=run.error_code or "", message=run.error_message or "")
            if failed
            else None,
            cut_off=run.cut_off,
            input_tokens=run.input_tokens,
            output_tokens=run.output_tokens,
            cost_usd=run.cost_usd,
            duration_ms=run.duration_ms,
        )

    @classmethod
    def ended(cls, event: ResultEvent) -> Self:
        return cls.build(event.run, event.output, event.failure_message)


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
        }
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
            return _replayed(found, stream=body.stream)
        held = found
    try:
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
async def look_up_run(run_id: uuid.UUID, caller: Reading, session: SessionDep) -> CallOut:
    """How a run ended that this same access key started. Any other run is a 404.

    So is one that is still going, or older than the harness keeps its runs. `output` is null unless
    the harness stores content, which is off by default: then `status` still says how it ended.

    Looking up runs has a pace of its own, 60 a minute or that of the key if it is higher. It takes
    nothing from the runs the key may start.
    """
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
