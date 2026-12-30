"""The workspace at a glance: what its harnesses did lately, what that cost and how they scored."""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, Integer, func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from tyrantera.core.db import SessionDep
from tyrantera.harness import projects
from tyrantera.harness.domain.evaluation import ResultStatus
from tyrantera.harness.models import (
    Evaluation,
    EvaluationResult,
    Harness,
    HarnessRevision,
    HarnessRun,
    Release,
)
from tyrantera.harness.releases import ReleaseStage
from tyrantera.harness.runtime.engine import RunState
from tyrantera.harness.runtime.evaluator import EvaluationStatus
from tyrantera.harness.trace_api import Volume, run_time, since, volume_of
from tyrantera.identity.access import Access, Permission, require, visible_harnesses

router = APIRouter(prefix="/v1/workspaces/{workspace_id}", tags=["overview"])

CanRead = Annotated[Access, Depends(require(Permission.harness_read))]

LISTED = 8


class Setup(BaseModel):
    """What the harnesses here have ever had done, whatever the period."""

    harness: bool
    run: bool = Field(description="Whether a run is still stored. Old ones are removed.")
    evaluation: bool
    release: bool


class HarnessActivity(BaseModel):
    id: uuid.UUID
    name: str
    runs: int
    completed: int
    p95_duration_ms: int | None
    cost_usd: float | None = Field(description="Estimated. Null when no run has a known cost.")
    production_revision: int | None


class LatestRun(BaseModel):
    id: uuid.UUID
    harness_id: uuid.UUID
    harness_name: str
    revision: int
    status: RunState
    model: str | None
    duration_ms: int
    tokens: int | None
    cost_usd: float | None
    started_at: datetime


class LatestEvaluation(BaseModel):
    id: uuid.UUID
    harness_id: uuid.UUID
    harness_name: str
    revision: int
    set_name: str
    passed: int
    total: int
    started_at: datetime


class Overview(BaseModel):
    """Of the harnesses this person may see that are not archived. Usage leaves out evaluations."""

    setup: Setup
    usage: Volume
    kept_days: int | None = Field(
        description="The shortest time that one of these harnesses keeps its runs, in days. A "
        "longer period than this may miss some. Null without harnesses."
    )
    harnesses: list[HarnessActivity] = Field(
        description="Those with the most runs in the period, busiest first."
    )
    latest_runs: list[LatestRun] = Field(description="Of the period, newest first.")
    evaluations: list[LatestEvaluation] = Field(
        description="The latest completed evaluation of each harness, newest first."
    )


@router.get("/overview")
async def get_overview(
    access: CanRead,
    session: SessionDep,
    days: Annotated[int, Query(ge=1, le=90)] = 7,
    project_id: uuid.UUID | None = None,
) -> Overview:
    """What the workspace's harnesses, or those of one project, did in the last days."""
    seen = select(Harness.id).where(
        Harness.workspace_id == access.workspace.id,
        Harness.archived_at.is_(None),
        Harness.id.in_(visible_harnesses(access)),
    )
    if project_id is not None:
        await projects.find(session, access, project_id)
        seen = seen.where(Harness.project_id == project_id)
    # Read once. The ids let every query below use the indexes that start with one.
    ids = list(await session.scalars(seen))
    within = (HarnessRun.harness_id.in_(ids), HarnessRun.started_at >= since(days))
    return Overview(
        setup=await _setup(session, ids),
        usage=await volume_of(session, within, days),
        kept_days=await _kept_days(session, ids),
        harnesses=await _busiest(session, ids, days),
        latest_runs=await _latest_runs(session, ids, days),
        evaluations=await _evaluations(session, ids),
    )


async def _setup(session: AsyncSession, ids: list[uuid.UUID]) -> Setup:
    def any_in(table: type[HarnessRun | Evaluation | Release]) -> ColumnElement[bool]:
        return select(table.id).where(table.harness_id.in_(ids)).exists()

    found = await session.execute(select(any_in(HarnessRun), any_in(Evaluation), any_in(Release)))
    run, evaluation, release = found.one()
    return Setup(harness=bool(ids), run=run, evaluation=evaluation, release=release)


async def _kept_days(session: AsyncSession, ids: list[uuid.UUID]) -> int | None:
    kept = HarnessRevision.config["observability"]["retention_days"].astext.cast(Integer)
    days: int | None = await session.scalar(
        select(func.min(kept))
        .join(
            Harness,
            (Harness.id == HarnessRevision.harness_id)
            & (Harness.head_revision == HarnessRevision.number),
        )
        .where(Harness.id.in_(ids))
    )
    return days


async def _busiest(session: AsyncSession, ids: list[uuid.UUID], days: int) -> list[HarnessActivity]:
    # The latest change to production is what it runs. It has no revision once emptied.
    production = (
        select(Release.revision)
        .where(Release.harness_id == Harness.id, Release.stage == ReleaseStage.production)
        .order_by(Release.number.desc())
        .limit(1)
        .scalar_subquery()
    )
    runs = func.count(HarnessRun.id)
    rows = await session.execute(
        select(
            Harness.id,
            Harness.name,
            runs.label("runs"),
            func.count().filter(HarnessRun.status == RunState.completed).label("completed"),
            run_time(0.95).label("p95_duration_ms"),
            func.sum(HarnessRun.cost_usd).label("cost_usd"),
            production.label("production_revision"),
        )
        .outerjoin(
            HarnessRun,
            (HarnessRun.harness_id == Harness.id) & (HarnessRun.started_at >= since(days)),
        )
        .where(Harness.id.in_(ids))
        .group_by(Harness.id)
        .order_by(runs.desc(), Harness.updated_at.desc(), Harness.id)
        .limit(LISTED)
    )
    return [HarnessActivity.model_validate(row, from_attributes=True) for row in rows]


async def _latest_runs(session: AsyncSession, ids: list[uuid.UUID], days: int) -> list[LatestRun]:
    rows = await session.execute(
        select(
            HarnessRun.id,
            HarnessRun.harness_id,
            Harness.name.label("harness_name"),
            HarnessRun.revision,
            HarnessRun.status,
            HarnessRun.model,
            HarnessRun.duration_ms,
            (HarnessRun.input_tokens + HarnessRun.output_tokens).label("tokens"),
            HarnessRun.cost_usd,
            HarnessRun.started_at,
        )
        .join(Harness, Harness.id == HarnessRun.harness_id)
        .where(HarnessRun.harness_id.in_(ids), HarnessRun.started_at >= since(days))
        .order_by(HarnessRun.started_at.desc(), HarnessRun.id.desc())
        .limit(LISTED)
    )
    return [LatestRun.model_validate(row, from_attributes=True) for row in rows]


async def _evaluations(session: AsyncSession, ids: list[uuid.UUID]) -> list[LatestEvaluation]:
    of_each = (
        select(Evaluation)
        .where(Evaluation.harness_id.in_(ids), Evaluation.status == EvaluationStatus.completed)
        .ext(distinct_on(Evaluation.harness_id))
        .order_by(Evaluation.harness_id, Evaluation.started_at.desc(), Evaluation.id)
        .subquery()
    )
    # Limited before the results are joined, so only theirs are read.
    newest = (
        select(of_each).order_by(of_each.c.started_at.desc(), of_each.c.id).limit(LISTED).subquery()
    )
    passed = func.count().filter(EvaluationResult.status == ResultStatus.passed)
    rows = await session.execute(
        select(
            newest.c.id,
            newest.c.harness_id,
            Harness.name.label("harness_name"),
            newest.c.revision,
            newest.c.set_name,
            passed.label("passed"),
            func.count().label("total"),
            newest.c.started_at,
        )
        .join(Harness, Harness.id == newest.c.harness_id)
        .join(EvaluationResult, EvaluationResult.evaluation_id == newest.c.id)
        .group_by(
            newest.c.id,
            newest.c.harness_id,
            Harness.name,
            newest.c.revision,
            newest.c.set_name,
            newest.c.started_at,
        )
        .order_by(newest.c.started_at.desc(), newest.c.id)
    )
    return [LatestEvaluation.model_validate(row, from_attributes=True) for row in rows]
