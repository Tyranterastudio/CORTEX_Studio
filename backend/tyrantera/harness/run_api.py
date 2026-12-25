import asyncio
import uuid
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, RootModel
from sqlalchemy import select

from tyrantera.core.db import SessionDep
from tyrantera.core.errors import Conflict, Invalid
from tyrantera.harness import service
from tyrantera.harness.domain.config import JsonObject, load_config
from tyrantera.harness.domain.validation import Severity, validate
from tyrantera.harness.models import HarnessRun
from tyrantera.harness.runtime.guardrails import screen
from tyrantera.harness.runtime.ollama import LocalModel, Ollama
from tyrantera.harness.runtime.prepare import Turn, candidates, prepare, run_blockers
from tyrantera.harness.runtime.provider import ProviderError
from tyrantera.harness.runtime.runner import RunEvent, Runner, RunOut, RunRequest
from tyrantera.identity.access import Access, CurrentUser, Permission, require

router = APIRouter(prefix="/v1", tags=["runs"])

CanRead = Annotated[Access, Depends(require(Permission.harness_read))]
CanRun = Annotated[Access, Depends(require(Permission.harness_run))]


class RunIn(BaseModel):
    revision: Annotated[int, Field(ge=1, le=2_147_483_647)] | None = Field(
        default=None, description="Null runs the latest."
    )
    values: Annotated[JsonObject, Field(max_length=200)] = Field(
        default={}, description="Variables, and `user_message`."
    )
    history: Annotated[list[Turn], Field(max_length=500)] = Field(
        default=[], description="Earlier turns, oldest first."
    )


class RunEventLine(RootModel[RunEvent]):
    """One line of the response."""


class LocalModels(BaseModel):
    problem: str | None = Field(description="Why the list is empty, when it could not be read.")
    models: list[LocalModel]


@router.get("/models/local")
async def list_local_models(request: Request, _: CurrentUser) -> LocalModels:
    """The models installed in the Ollama this server talks to."""
    ollama: Ollama | None = request.app.state.ollama
    if ollama is None:
        return LocalModels(problem="Ollama is turned off on this server.", models=[])
    try:
        return LocalModels(problem=None, models=await ollama.models())
    except ProviderError as error:
        return LocalModels(problem=error.message, models=[])


@router.post(
    "/workspaces/{workspace_id}/harnesses/{harness_id}/runs",
    response_class=StreamingResponse,
    responses={
        200: {
            "model": RunEventLine,
            "description": "One JSON event per line (`application/x-ndjson`), ending in a result",
        }
    },
)
async def run_harness(
    harness_id: uuid.UUID, body: RunIn, access: CanRun, session: SessionDep, request: Request
) -> StreamingResponse:
    """Run a saved revision and stream what happens. Closing the connection stops the run."""
    harness = await service.get(session, access, harness_id)
    if harness.archived_at is not None:
        raise Conflict("This harness is archived. Restore it to run it.", code="archived")
    revision = await service.get_revision(session, harness, body.revision or harness.head_revision)
    config = load_config(revision.config)
    errors = [i for i in validate(config) if i.severity == Severity.error]
    if blocked := errors or run_blockers(config):
        raise Invalid(blocked[0].message, code="not_runnable", details=blocked)

    screened = await asyncio.to_thread(screen, config, body.values, body.history)
    prepared = prepare(config, screened.values, screened.history)
    bindings, reason = candidates(config, screened.values)
    # Model calls are slow, so the database connection goes back before the first one.
    await session.close()
    runner: Runner = request.app.state.runner
    events = runner.start(
        RunRequest(
            workspace_id=access.workspace.id,
            harness_id=harness.id,
            user_id=access.user.id,
            revision=revision.number,
            config=config,
            prepared=prepared,
            candidates=bindings,
            reason=reason,
            decisions=screened.decisions,
        ),
        request.is_disconnected,
    )
    return StreamingResponse(
        _lines(events),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


async def _lines(events: AsyncGenerator[RunEvent]) -> AsyncIterator[str]:
    async with aclosing(events):
        async for event in events:
            yield event.model_dump_json() + "\n"


@router.get("/workspaces/{workspace_id}/harnesses/{harness_id}/runs")
async def list_runs(
    harness_id: uuid.UUID,
    access: CanRead,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[RunOut]:
    """The latest runs. Prompts and responses are not stored."""
    harness = await service.get(session, access, harness_id)
    runs = await session.scalars(
        select(HarnessRun)
        .where(HarnessRun.harness_id == harness.id)
        .order_by(HarnessRun.started_at.desc(), HarnessRun.id)
        .limit(limit)
    )
    return [RunOut.build(run) for run in runs]
