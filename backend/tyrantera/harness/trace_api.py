"""Reading what runs did: one at a time as a trace, or added up as usage."""

import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, Date, cast, func, select, tuple_
from sqlalchemy.dialects.postgresql import JSONPATH
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from tyrantera.core.db import SessionDep
from tyrantera.core.errors import NotFound
from tyrantera.core.pagination import decode_cursor, encode_cursor
from tyrantera.harness import service
from tyrantera.harness.models import BackgroundRun, HarnessRun
from tyrantera.harness.runtime.engine import RunState
from tyrantera.harness.runtime.runner import RunContent, RunOut
from tyrantera.harness.runtime.trace import Span, spans
from tyrantera.identity.access import Access, Permission, require

router = APIRouter(prefix="/v1/workspaces/{workspace_id}/harnesses/{harness_id}", tags=["traces"])

CanRead = Annotated[Access, Depends(require(Permission.harness_read))]


class RunPage(BaseModel):
    items: list[RunOut]
    next_cursor: str | None
    unfinished: int = Field(
        description="Background runs of this harness that wait or go on. They are listed once they "
        "have ended."
    )


class TraceOut(BaseModel):
    run: RunOut
    spans: list[Span]
    content: RunContent | None = Field(
        description="Null unless the harness stores prompts and responses."
    )


class UsageDay(BaseModel):
    day: date
    completed: int
    unsuccessful: int
    tokens: int
    cost_usd: float | None


class ModelUsage(BaseModel):
    model: str
    runs: int
    completed: int
    average_duration_ms: int | None
    p50_duration_ms: int | None
    p95_duration_ms: int | None
    tokens: int
    cost_usd: float | None


class Volume(BaseModel):
    """Times are of completed runs only. Tokens are those the provider counted."""

    runs: int
    completed: int
    average_duration_ms: int | None
    p95_duration_ms: int | None
    input_tokens: int
    output_tokens: int
    cached_tokens: int = Field(
        description="The part of the input that providers reported as read from their cache."
    )
    cost_usd: float | None = Field(
        description="Estimated from list prices. Null when no run has a known cost."
    )
    without_cost: int = Field(description="Runs that used tokens at a price that is not known.")
    blocked: int = Field(description="Runs that a guardrail stopped.")
    days: list[UsageDay] = Field(description="Every day of the period, in UTC, oldest first.")
    models: list[ModelUsage] = Field(description="By the model that was asked last.")


class Usage(Volume):
    with_fallback: int = Field(description="Runs that moved on to another model.")
    with_retry: int = Field(description="Runs that tried a call again.")
    with_tools: int
    near_limit: int = Field(description="Runs that came near one of their limits.")


@router.get("/runs")
async def list_runs(
    harness_id: uuid.UUID,
    access: CanRead,
    session: SessionDep,
    outcome: Literal["completed", "unsuccessful"] | None = None,
    revision: Annotated[int | None, Query(ge=1, le=2_147_483_647)] = None,
    model: Annotated[str | None, Query(max_length=200)] = None,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> RunPage:
    """The latest runs, newest first."""
    harness = await service.get(session, access, harness_id)
    query = (
        select(HarnessRun)
        .where(HarnessRun.harness_id == harness.id)
        .order_by(HarnessRun.started_at.desc(), HarnessRun.id.desc())
        .limit(limit + 1)
    )
    if outcome == "completed":
        query = query.where(HarnessRun.status == RunState.completed)
    elif outcome == "unsuccessful":
        query = query.where(HarnessRun.status != RunState.completed)
    if revision is not None:
        query = query.where(HarnessRun.revision == revision)
    if model is not None:
        query = query.where(HarnessRun.model == model)
    if cursor:
        query = query.where(tuple_(HarnessRun.started_at, HarnessRun.id) < decode_cursor(cursor))
    rows = list(await session.scalars(query))
    items = [RunOut.build(run) for run in rows[:limit]]
    more = len(rows) > limit
    unfinished = await session.scalar(
        select(func.count())
        .select_from(BackgroundRun)
        .where(
            BackgroundRun.workspace_id == harness.workspace_id,
            BackgroundRun.harness_id == harness.id,
            BackgroundRun.ended_at.is_(None),
        )
    )
    return RunPage(
        items=items,
        unfinished=unfinished or 0,
        next_cursor=encode_cursor(items[-1].started_at, items[-1].id) if more else None,
    )


@router.get("/runs/{run_id}")
async def get_trace(
    harness_id: uuid.UUID, run_id: uuid.UUID, access: CanRead, session: SessionDep
) -> TraceOut:
    harness = await service.get(session, access, harness_id)
    row = await session.scalar(
        select(HarnessRun)
        .where(HarnessRun.id == run_id, HarnessRun.harness_id == harness.id)
        .options(undefer(HarnessRun.content))
    )
    if row is None:
        raise NotFound("Run not found. Runs are removed after the harness's retention time.")
    run = RunOut.build(row)
    return TraceOut(
        run=run,
        spans=spans(run.steps, run.duration_ms),
        content=RunContent.model_validate(row.content) if row.content else None,
    )


def _has_step(path: str) -> ColumnElement[int]:
    """How many runs have a step that matches a JSON path filter."""
    matching = cast(f"$[*] ? ({path})", JSONPATH)
    return func.count().filter(func.jsonb_path_exists(HarnessRun.steps, matching))


@router.get("/usage")
async def get_usage(
    harness_id: uuid.UUID,
    access: CanRead,
    session: SessionDep,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
) -> Usage:
    """What the runs of the last days add up to. Evaluations are not counted."""
    harness = await service.get(session, access, harness_id)
    within = (HarnessRun.harness_id == harness.id, HarnessRun.started_at >= since(days))
    volume = await volume_of(session, within, days)
    # Steps take most of the time to read. Postgres can only share that between its workers when it
    # is apart from the percentiles.
    steps = (
        await session.execute(
            select(
                _has_step('@.type == "failure" && @.then == "fallback"').label("fallback"),
                _has_step('@.type == "failure" && @.then == "retry"').label("retry"),
                _has_step('@.type == "tool"').label("tools"),
                _has_step('@.type == "warning"').label("warned"),
            ).where(*within)
        )
    ).one()
    return Usage(
        **volume.model_dump(),
        with_fallback=steps.fallback,
        with_retry=steps.retry,
        with_tools=steps.tools,
        near_limit=steps.warned,
    )


def since(days: int) -> datetime:
    """When a period of so many days began, counting today, in UTC."""
    first = datetime.now(UTC).date() - timedelta(days=days - 1)
    return datetime(first.year, first.month, first.day, tzinfo=UTC)


async def volume_of(
    session: AsyncSession, within: Sequence[ColumnElement[bool]], days: int
) -> Volume:
    """What the runs that match add up to."""
    done = HarnessRun.status == RunState.completed
    completed = func.count().filter(done)
    average = func.avg(HarnessRun.duration_ms).filter(done)
    tokens_in = func.coalesce(func.sum(HarnessRun.input_tokens), 0)
    tokens_out = func.coalesce(func.sum(HarnessRun.output_tokens), 0)
    tokens_cached = func.coalesce(func.sum(HarnessRun.cached_tokens), 0)
    cost = func.sum(HarnessRun.cost_usd)

    totals = (
        await session.execute(
            select(
                func.count().label("runs"),
                completed.label("completed"),
                average.label("average"),
                run_time(0.95).label("p95"),
                tokens_in.label("input"),
                tokens_out.label("output"),
                tokens_cached.label("cached"),
                cost.label("cost"),
                func.count()
                .filter(HarnessRun.input_tokens.is_not(None), HarnessRun.cost_usd.is_(None))
                .label("without_cost"),
                func.count().filter(HarnessRun.error_code == "policy_blocked").label("blocked"),
            ).where(*within)
        )
    ).one()
    day = cast(func.timezone("UTC", HarnessRun.started_at), Date)
    by_day = {
        when: UsageDay(day=when, completed=ok, unsuccessful=total - ok, tokens=tokens, cost_usd=usd)
        for when, ok, total, tokens, usd in await session.execute(
            select(day, completed, func.count(), tokens_in + tokens_out, cost)
            .where(*within)
            .group_by(day)
        )
    }
    models = await session.execute(
        select(
            HarnessRun.model.label("model"),
            func.count().label("runs"),
            completed.label("completed"),
            average.label("average"),
            run_time(0.5).label("p50"),
            run_time(0.95).label("p95"),
            (tokens_in + tokens_out).label("tokens"),
            cost.label("cost"),
        )
        .where(*within, HarnessRun.model.is_not(None))
        .group_by(HarnessRun.model)
        .order_by(func.count().desc(), HarnessRun.model)
        .limit(20)
    )
    first = since(days).date()
    return Volume(
        runs=totals.runs,
        completed=totals.completed,
        average_duration_ms=_whole(totals.average),
        p95_duration_ms=totals.p95,
        input_tokens=totals.input,
        output_tokens=totals.output,
        cached_tokens=totals.cached,
        cost_usd=totals.cost,
        without_cost=totals.without_cost,
        blocked=totals.blocked,
        days=[
            by_day.get(when)
            or UsageDay(day=when, completed=0, unsuccessful=0, tokens=0, cost_usd=None)
            for when in (first + timedelta(days=n) for n in range(days))
        ],
        models=[
            ModelUsage(
                model=m.model,
                runs=m.runs,
                completed=m.completed,
                average_duration_ms=_whole(m.average),
                p50_duration_ms=m.p50,
                p95_duration_ms=m.p95,
                tokens=m.tokens,
                cost_usd=m.cost,
            )
            for m in models
        ],
    )


def run_time(share: float) -> ColumnElement[int]:
    """The time that this share of the completed runs took at most."""
    return (
        func.percentile_disc(share)
        .within_group(HarnessRun.duration_ms)
        .filter(HarnessRun.status == RunState.completed)
    )


def _whole(value: object) -> int | None:
    return None if value is None else round(float(str(value)))
