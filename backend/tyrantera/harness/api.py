import asyncio
import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, StringConstraints

from tyrantera.core.db import SessionDep
from tyrantera.core.errors import Invalid
from tyrantera.core.pagination import encode_cursor
from tyrantera.harness import service
from tyrantera.harness.domain import registry
from tyrantera.harness.domain.budget import Budget, estimate
from tyrantera.harness.domain.config import (
    ContextSourceKind,
    HarnessConfig,
    JsonObject,
    Module,
    Provider,
    Text,
    load_config,
)
from tyrantera.harness.domain.context import AssembledContext, assemble
from tyrantera.harness.domain.diff import Change
from tyrantera.harness.domain.pipeline import Stage, describe
from tyrantera.harness.domain.prompt import Section, conditions_met, render, value_problems
from tyrantera.harness.domain.validation import (
    Issue,
    ModuleStatus,
    Severity,
    draft_budget,
    module_statuses,
    validate,
)
from tyrantera.harness.models import Harness, HarnessRevision
from tyrantera.harness.projects import in_project
from tyrantera.harness.releases import refuse_while_live
from tyrantera.harness.runtime.output import check
from tyrantera.harness.runtime.prepare import run_blockers
from tyrantera.identity.access import (
    ROLE_PERMISSIONS,
    Access,
    CurrentUser,
    Permission,
    ensure,
    require,
    require_somewhere,
)
from tyrantera.identity.models import Role

router = APIRouter(prefix="/v1", tags=["harnesses"])

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2_000)]
RevisionNumber = Annotated[int, Field(ge=1, le=2_147_483_647)]

# Repeating a long value many times would otherwise let a small request build a huge response.
MAX_PREVIEW_CHARACTERS = 1_000_000

CanRead = Annotated[Access, Depends(require(Permission.harness_read))]
CanWrite = Annotated[Access, Depends(require(Permission.harness_write))]
CanArchive = Annotated[Access, Depends(require(Permission.harness_archive))]


class HarnessCreate(BaseModel):
    name: Name
    description: Description = ""
    config: HarnessConfig = Field(default_factory=HarnessConfig)
    project_id: uuid.UUID | None = Field(
        default=None, description="Your role there has to allow it. Null puts it in none."
    )


class HarnessPatch(BaseModel):
    name: Name | None = None
    description: Description | None = None


class ConfigSave(BaseModel):
    base_revision: RevisionNumber
    config: HarnessConfig
    message: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ""


class RevisionRestore(BaseModel):
    base_revision: RevisionNumber


class ConfigReport(BaseModel):
    """What the server makes of a configuration, saved or not."""

    issues: list[Issue]
    modules: dict[Module, ModuleStatus]
    pipeline: list[Stage]
    budget: Budget
    run_blockers: list[Issue] = Field(description="Settings this version cannot run with yet.")

    @classmethod
    def build(cls, config: HarnessConfig) -> "ConfigReport":
        issues = validate(config)
        return cls(
            issues=issues,
            modules=module_statuses(config, issues),
            pipeline=describe(config),
            budget=draft_budget(config),
            run_blockers=run_blockers(config),
        )


class ValidationOut(BaseModel):
    config: HarnessConfig = Field(description="The input with every default filled in.")
    report: ConfigReport


class PreviewIn(BaseModel):
    config: HarnessConfig
    values: Annotated[JsonObject, Field(max_length=200)] = {}


class PreviewOut(BaseModel):
    sections: list[Section] = Field(description="What a model would receive, in order.")
    conditions_met: list[bool] = Field(
        description="Whether each conditional instruction applied, in the order they are listed."
    )
    problems: dict[str, str] = Field(description="Why a value would be refused, by variable.")
    budget: Budget


class ContextPreviewIn(BaseModel):
    config: HarnessConfig
    contents: dict[ContextSourceKind, Annotated[list[Text], Field(max_length=500)]] = Field(
        default={}, description="Test items for each source, oldest first."
    )


class ModelRegistry(BaseModel):
    sources: dict[Provider, registry.Source] = Field(
        description="Where the facts came from, for each provider whose models are listed."
    )
    models: list[registry.ModelSpec]
    apis: dict[Provider, registry.ApiLimits] = Field(
        description="What each provider's API takes, for models that are not listed."
    )


class HarnessSummary(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID | None
    permissions: list[Permission] = Field(
        description="What you may do with this harness, which its project can change."
    )
    name: str
    description: str
    head_revision: int
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None
    error_count: int
    warning_count: int
    models: list[str]
    modules: dict[Module, ModuleStatus]


class HarnessPage(BaseModel):
    items: list[HarnessSummary]
    next_cursor: str | None


class HarnessOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID | None
    permissions: list[Permission] = Field(
        description="What you may do with this harness, which its project can change."
    )
    name: str
    description: str
    head_revision: int
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None
    content_hash: str
    config: HarnessConfig
    report: ConfigReport

    @classmethod
    def build(cls, harness: Harness, revision: HarnessRevision, role: Role) -> "HarnessOut":
        config = load_config(revision.config)
        return cls(
            id=harness.id,
            workspace_id=harness.workspace_id,
            project_id=harness.project_id,
            permissions=sorted(ROLE_PERMISSIONS[role]),
            name=harness.name,
            description=harness.description,
            head_revision=harness.head_revision,
            created_at=harness.created_at,
            updated_at=harness.updated_at,
            archived_at=harness.archived_at,
            content_hash=revision.content_hash,
            config=config,
            report=ConfigReport.build(config),
        )


class RevisionSummary(BaseModel):
    number: int
    message: str
    author_name: str
    created_at: datetime
    content_hash: str
    restored_from: int | None
    error_count: int
    warning_count: int


class RevisionPage(BaseModel):
    items: list[RevisionSummary]
    next_before: int | None


class RevisionOut(BaseModel):
    number: int
    message: str
    created_at: datetime
    content_hash: str
    config: HarnessConfig


class Comparison(BaseModel):
    before: int
    after: int
    changes: list[Change]


class OutputCheckIn(BaseModel):
    config: HarnessConfig
    text: Annotated[str, Field(max_length=100_000)]


class OutputCheckOut(BaseModel):
    problems: list[str] = Field(description="Empty when a run would accept it.")


@router.get("/harness-config/schema")
async def config_schema() -> dict[str, Any]:
    """The JSON Schema of a harness configuration, for editors and external tooling."""
    return HarnessConfig.model_json_schema()


@router.post("/harness-config/validate")
async def validate_config(config: HarnessConfig, _: CurrentUser) -> ValidationOut:
    """Check a configuration without saving it."""
    # A large schema takes a second or more to check.
    report = await asyncio.to_thread(ConfigReport.build, config)
    return ValidationOut(config=config, report=report)


@router.post("/harness-config/preview")
async def preview_config(body: PreviewIn, _: CurrentUser) -> PreviewOut:
    """Render the prompts with test values. Nothing is stored, and no model is called."""
    sections = render(body.config, body.values)
    if sum(s.characters for s in sections) > MAX_PREVIEW_CHARACTERS:
        raise Invalid("The rendered prompt is too long to preview.", code="preview_too_large")
    return PreviewOut(
        sections=sections,
        conditions_met=conditions_met(body.config, body.values),
        problems=value_problems(body.config, body.values),
        budget=estimate(body.config, sections),
    )


@router.post("/harness-config/context")
async def preview_context(body: ContextPreviewIn, _: CurrentUser) -> AssembledContext:
    """Show what test content would be kept, cut or dropped. Nothing is stored."""
    return assemble(body.config, body.contents)


@router.post("/harness-config/output")
async def check_output(body: OutputCheckIn, _: CurrentUser) -> OutputCheckOut:
    """Check an example against the output contract, as a run would. Nothing is stored."""
    config = body.config
    schema = config.output.json_schema
    if config.output.format != "json" or schema is None:
        raise Invalid("This harness answers in free text, so there is nothing to check.")
    found = [i for i in validate(config) if i.severity == Severity.error]
    path = "output.json_schema"
    if unusable := [i for i in [*found, *run_blockers(config)] if i.path.startswith(path)]:
        raise Invalid(unusable[0].message, code="not_runnable", details=unusable)
    return OutputCheckOut(problems=await asyncio.to_thread(check, body.text, schema))


@router.get("/models")
async def list_models(_: CurrentUser) -> ModelRegistry:
    """Models whose limits, parameters and list prices are known."""
    return ModelRegistry(
        sources=registry.SOURCES,
        models=list(registry.MODELS),
        apis=registry.API_LIMITS,
    )


@router.get("/workspaces/{workspace_id}/harnesses")
async def list_harnesses(
    access: CanRead,
    session: SessionDep,
    search: Annotated[str, Query(max_length=80)] = "",
    archived: bool = False,
    project_id: Annotated[uuid.UUID | None, Query(description="Only those in it.")] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> HarnessPage:
    rows = await service.list_page(
        session,
        access,
        search=search,
        archived=archived,
        project_id=project_id,
        cursor=cursor,
        limit=limit + 1,
    )
    items = []
    for harness, revision, role in rows[:limit]:
        config = load_config(revision.config)
        issues = validate(config)
        errors = sum(i.severity == Severity.error for i in issues)
        items.append(
            HarnessSummary(
                id=harness.id,
                project_id=harness.project_id,
                permissions=sorted(ROLE_PERMISSIONS[role]),
                name=harness.name,
                description=harness.description,
                head_revision=harness.head_revision,
                created_at=harness.created_at,
                updated_at=harness.updated_at,
                archived_at=harness.archived_at,
                error_count=errors,
                warning_count=len(issues) - errors,
                models=[b.model for b in config.models.bindings],
                modules=module_statuses(config, issues),
            )
        )
    more = len(rows) > limit
    return HarnessPage(
        items=items,
        next_cursor=encode_cursor(items[-1].updated_at, items[-1].id) if more else None,
    )


async def _out(session: SessionDep, access: Access, harness: Harness) -> HarnessOut:
    revision = await service.get_revision(session, harness, harness.head_revision)
    return HarnessOut.build(harness, revision, access.role)


@router.post("/workspaces/{workspace_id}/harnesses", status_code=201)
async def create_harness(
    body: HarnessCreate,
    access: Annotated[Access, Depends(require_somewhere(Permission.harness_write))],
    session: SessionDep,
) -> HarnessOut:
    access = await in_project(session, access, body.project_id)
    ensure(access.role, Permission.harness_write)
    harness = await service.create(
        session,
        access,
        name=body.name,
        description=body.description,
        config=body.config,
        project_id=body.project_id,
    )
    await session.commit()
    return await _out(session, access, harness)


@router.get("/workspaces/{workspace_id}/harnesses/{harness_id}")
async def get_harness(harness_id: uuid.UUID, access: CanRead, session: SessionDep) -> HarnessOut:
    return await _out(session, access, await service.get(session, access, harness_id))


@router.patch("/workspaces/{workspace_id}/harnesses/{harness_id}")
async def update_harness(
    harness_id: uuid.UUID, body: HarnessPatch, access: CanWrite, session: SessionDep
) -> HarnessOut:
    harness = await service.update_details(
        session, access, harness_id, name=body.name, description=body.description
    )
    await session.commit()
    return await _out(session, access, harness)


@router.post("/workspaces/{workspace_id}/harnesses/{harness_id}/archive")
async def archive_harness(
    harness_id: uuid.UUID, access: CanArchive, session: SessionDep
) -> HarnessOut:
    harness = await service.set_archived(session, access, harness_id, True)
    await refuse_while_live(session, harness)
    await session.commit()
    return await _out(session, access, harness)


@router.post("/workspaces/{workspace_id}/harnesses/{harness_id}/unarchive")
async def unarchive_harness(
    harness_id: uuid.UUID, access: CanArchive, session: SessionDep
) -> HarnessOut:
    harness = await service.set_archived(session, access, harness_id, False)
    await session.commit()
    return await _out(session, access, harness)


@router.put("/workspaces/{workspace_id}/harnesses/{harness_id}/config")
async def save_config(
    harness_id: uuid.UUID, body: ConfigSave, access: CanWrite, session: SessionDep
) -> HarnessOut:
    """Save the configuration as a new revision. Saving identical content adds nothing."""
    harness, revision = await service.save_config(
        session,
        access,
        harness_id,
        config=body.config,
        base_revision=body.base_revision,
        message=body.message,
    )
    await session.commit()
    return HarnessOut.build(harness, revision, access.role)


@router.get("/workspaces/{workspace_id}/harnesses/{harness_id}/revisions")
async def list_revisions(
    harness_id: uuid.UUID,
    access: CanRead,
    session: SessionDep,
    before: Annotated[int | None, Query(ge=1, le=2_147_483_647)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> RevisionPage:
    harness = await service.get(session, access, harness_id)
    rows = await service.list_revisions(session, harness, before=before, limit=limit + 1)
    items = [
        RevisionSummary(
            number=r.number,
            message=r.message,
            author_name=author,
            created_at=r.created_at,
            content_hash=r.content_hash,
            restored_from=r.restored_from,
            error_count=r.error_count,
            warning_count=r.warning_count,
        )
        for r, author in rows[:limit]
    ]
    return RevisionPage(items=items, next_before=items[-1].number if len(rows) > limit else None)


@router.get("/workspaces/{workspace_id}/harnesses/{harness_id}/revisions/{number}")
async def get_revision(
    harness_id: uuid.UUID, number: RevisionNumber, access: CanRead, session: SessionDep
) -> RevisionOut:
    harness = await service.get(session, access, harness_id)
    r = await service.get_revision(session, harness, number)
    return RevisionOut(
        number=r.number,
        message=r.message,
        created_at=r.created_at,
        content_hash=r.content_hash,
        config=load_config(r.config),
    )


@router.post("/workspaces/{workspace_id}/harnesses/{harness_id}/revisions/{number}/restore")
async def restore_revision(
    harness_id: uuid.UUID,
    number: RevisionNumber,
    body: RevisionRestore,
    access: CanWrite,
    session: SessionDep,
) -> HarnessOut:
    """Copy an earlier configuration into a new revision. History is never rewritten."""
    harness, revision = await service.restore_revision(
        session, access, harness_id, number, base_revision=body.base_revision
    )
    await session.commit()
    return HarnessOut.build(harness, revision, access.role)


@router.get("/workspaces/{workspace_id}/harnesses/{harness_id}/compare")
async def compare_revisions(
    harness_id: uuid.UUID,
    access: CanRead,
    session: SessionDep,
    before: Annotated[int, Query(ge=1, le=2_147_483_647)],
    after: Annotated[int, Query(ge=1, le=2_147_483_647)],
) -> Comparison:
    harness = await service.get(session, access, harness_id)
    changes = await service.compare(session, harness, before, after)
    return Comparison(before=before, after=after, changes=changes)
