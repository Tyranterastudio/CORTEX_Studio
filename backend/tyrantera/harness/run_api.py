import uuid
from typing import Annotated, Self

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, RootModel, model_validator

from tyrantera.audit import service as audit
from tyrantera.core.config import SettingsDep
from tyrantera.core.db import SessionDep
from tyrantera.core.errors import Conflict, Invalid, NotFound
from tyrantera.harness import service
from tyrantera.harness.credentials import require_tool_credential
from tyrantera.harness.domain.config import GuardrailStage, JsonObject, Slug, load_config
from tyrantera.harness.domain.validation import Severity, validate
from tyrantera.harness.launch import STREAM_HEADERS, Input, launch, lines
from tyrantera.harness.releases import ReleaseStage
from tyrantera.harness.runtime.guardrails import PolicyEvent, policies
from tyrantera.harness.runtime.ollama import LocalModel, Ollama
from tyrantera.harness.runtime.prepare import run_blockers
from tyrantera.harness.runtime.provider import ProviderError, ToolCall
from tyrantera.harness.runtime.runner import RunEvent, Runner
from tyrantera.harness.runtime.toolbox import Answer, ToolEvent
from tyrantera.identity.access import (
    Access,
    CurrentUser,
    Permission,
    may,
    require,
    require_somewhere,
    roles_in,
)

router = APIRouter(prefix="/v1", tags=["runs"])

CanRun = Annotated[Access, Depends(require(Permission.harness_run))]


class RunIn(Input):
    revision: Annotated[int, Field(ge=1, le=2_147_483_647)] | None = Field(
        default=None, description="Null runs the latest."
    )
    stage: ReleaseStage | None = Field(
        default=None, description="Run whatever revision is in this stage. Not with `revision`."
    )

    model: Slug | None = Field(
        default=None,
        description="The id of one model of the revision, to use without routing or fallback. "
        "For comparing models. Not with `stage`.",
    )

    @model_validator(mode="after")
    def _one_choice(self) -> Self:
        if self.revision is not None and self.stage is not None:
            raise ValueError("name a revision or a stage, not both")
        if self.model is not None and self.stage is not None:
            raise ValueError("a stage runs the model its revision chooses, so name no model")
        return self


class ApprovalIn(BaseModel):
    approved: bool


class ToolTestIn(BaseModel):
    arguments: Annotated[JsonObject, Field(max_length=200)] = {}


class ToolTestOut(BaseModel):
    event: ToolEvent
    decisions: list[PolicyEvent]
    not_judged: list[str] = Field(
        description="Policies that a model judges in a run. A test asks no model, so it skips them."
    )
    text: str = Field(description="What a model would be told.")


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
    harness_id: uuid.UUID,
    body: RunIn,
    access: CanRun,
    session: SessionDep,
    settings: SettingsDep,
    request: Request,
) -> StreamingResponse:
    """Run a saved revision and stream what happens. Closing the connection stops the run."""
    harness = await service.get(session, access, harness_id)
    events = await launch(
        session,
        settings,
        request,
        harness,
        body,
        revision=body.revision,
        stage=body.stage,
        model=body.model,
        user_id=access.user.id,
    )
    return StreamingResponse(
        lines(events), media_type="application/x-ndjson", headers=STREAM_HEADERS
    )


@router.post("/workspaces/{workspace_id}/runs/{run_id}/approvals/{call_id}", status_code=204)
async def decide_tool_call(
    run_id: uuid.UUID,
    call_id: uuid.UUID,
    body: ApprovalIn,
    access: Annotated[Access, Depends(require_somewhere(Permission.harness_run))],
    session: SessionDep,
    request: Request,
) -> None:
    """Approve or decline what one of your runs is waiting on: a tool call or a policy."""
    roles = await roles_in(session, access)
    runner: Runner = request.app.state.runner
    runner.decide(
        workspace_id=access.workspace.id,
        run_id=run_id,
        call_id=call_id,
        user_id=access.user.id,
        harnesses={h for h, role in roles.items() if may(role, Permission.harness_run)},
        approved=body.approved,
    )


@router.post("/workspaces/{workspace_id}/harnesses/{harness_id}/tools/{name}/test")
async def test_tool(
    harness_id: uuid.UUID,
    name: str,
    body: ToolTestIn,
    access: CanRun,
    session: SessionDep,
    request: Request,
) -> ToolTestOut:
    """Make one real call to a tool of the latest revision. Asking for it counts as approval."""
    harness = await service.get(session, access, harness_id)
    if harness.archived_at is not None:
        raise Conflict("This harness is archived. Restore it to test its tools.", code="archived")
    revision = await service.get_revision(session, harness, harness.head_revision)
    config = load_config(revision.config)
    index = next(
        (i for i, t in enumerate(config.tools.items) if t.name == name and t.enabled), None
    )
    if index is None:
        raise NotFound("This harness has no such tool turned on.")
    paths = (f"tools.items[{index}]", "guardrails.")
    errors = [i for i in validate(config) if i.severity == Severity.error]
    blocked = [i for i in [*errors, *run_blockers(config)] if i.path.startswith(paths)]
    if blocked:
        raise Invalid(blocked[0].message, code="not_runnable", details=blocked)

    await require_tool_credential(session, access.workspace.id, config, name)

    audit.record(
        session,
        workspace_id=access.workspace.id,
        actor_id=access.user.id,
        action="tool.tested",
        target_type="harness",
        target_id=harness.id,
        target_label=harness.name,
        tool=name,
    )
    # Recorded first, so a call that changes something always leaves a mark.
    await session.commit()
    await session.close()

    runner: Runner = request.app.state.runner
    toolbox = runner.toolbox(access.workspace.id, config)
    skipped = [p.id for p in policies(config, GuardrailStage.tool, judged=True)]
    checked = await toolbox.check(ToolCall(name, body.arguments))
    if isinstance(checked, Answer):
        return ToolTestOut(
            event=checked.event,
            decisions=checked.decisions,
            not_judged=skipped,
            text=checked.text,
        )
    # A test is not a way round a reviewer.
    stops = ("blocked", "escalated")
    if blocking := [d for d in checked.decisions if d.decision in stops]:
        event = ToolEvent(tool=name, status="refused", detail=_refusal(blocking[0]))
        return ToolTestOut(event=event, decisions=checked.decisions, not_judged=skipped, text="")
    answer = await toolbox.use(checked, uuid.uuid4(), approved=True)
    decisions = [*checked.decisions, *answer.decisions]
    held = any(d.decision in stops for d in answer.decisions)
    return ToolTestOut(
        event=answer.event,
        decisions=decisions,
        not_judged=skipped,
        text="" if held else answer.text,
    )


def _refusal(decision: PolicyEvent) -> str:
    if decision.decision == "blocked":
        return decision.detail
    return f"{decision.detail} In a run, a reviewer would decide."
